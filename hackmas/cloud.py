"""Tigris-backed single-job worker and Pinecone retrieval. Credentials stay local/Fly."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import urllib.request
import uuid


def request(url, body=None, method=None, headers=None):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=120) as response:
        return response.read()


def pinecone(gateway, operation, body):
    if not gateway.startswith('https://api.sprites.dev/v1/gateway/custom_api/'):
        raise ValueError('Expected Fly custom API gateway')
    return json.loads(request(gateway + '/namespaces/archive/documents/' + operation,
        json.dumps(body).encode(), 'POST', {'Content-Type': 'application/json',
        'X-Pinecone-Api-Version': '2026-10'}))


def storage():
    import boto3
    raw = Path('local/hackmas/tigris-bootstrap.private.txt').read_text(encoding='utf-8')
    values = {k: v.strip().strip('"') for k, v in re.findall(
        r'([A-Z_]{3,})\s*[:=]\s*([^\r\n]+)', raw)}
    return boto3.client('s3', endpoint_url='https://t3.storage.dev', region_name='auto',
        aws_access_key_id=values['AWS_ACCESS_KEY_ID'],
        aws_secret_access_key=values['AWS_SECRET_ACCESS_KEY'])


def prepare(session, plan_path, publish_box=False):
    """Publish explicit finalized evidence and issue one-hour scoped transfer URLs."""
    from hackmas.agent import inventory
    state = json.loads(Path('local/hackmas/connection.json').read_text())
    if publish_box and not all(state.get(key) for key in ['box_gateway_url', 'box_folder_id']):
        raise ValueError('Box connection and project folder must be configured first')
    client, bucket = storage(), state['tigris_bucket']
    session = session.resolve()
    data = inventory(session)
    paths = set()
    for page in data['pages']:
        paths.add(page['source'])
        for asset in page['audio'] + page['images']:
            paths.add(asset)
            paths.add(str(Path(asset).with_suffix('.json')).replace('\\', '/'))
    if not paths:
        raise ValueError('No finalized evidence')
    sizes = [(session / relative).stat().st_size for relative in paths]
    if max(sizes) > 64 * 1024 * 1024 or sum(sizes) > 256 * 1024 * 1024:
        raise ValueError('Prototype transfer budget exceeded: 64 MiB/object, 256 MiB/job')
    run_id = str(uuid.uuid4())
    inputs = []
    for relative in sorted(paths):
        source = session / relative
        if not source.resolve().is_relative_to(session):
            raise ValueError('Source escapes session')
        with source.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        key = 'objects/sha256/' + digest
        client.upload_file(str(source), bucket, key, ExtraArgs={'Metadata': {'sha256': digest}})
        # Read-back verification, independent of multipart ETags.
        remote = client.get_object(Bucket=bucket, Key=key)['Body']
        check = hashlib.sha256()
        for chunk in iter(lambda: remote.read(1024 * 1024), b''):
            check.update(chunk)
        remote.close()
        if check.hexdigest() != digest:
            raise ValueError('Upload integrity check failed')
        inputs.append({'path': relative, 'sha256': digest, 'uri': f's3://{bucket}/{key}',
            'get_url': client.generate_presigned_url('get_object', Params={'Bucket': bucket, 'Key': key}, ExpiresIn=3600)})
    manifest = {'schema_version': 1, 'run_id': run_id,
                'inputs': [{k: v for k, v in item.items() if k != 'get_url'} for item in inputs]}
    prefix = 'runs/' + run_id + '/'
    client.put_object(Bucket=bucket, Key=prefix + 'input-manifest.json', Body=json.dumps(manifest).encode())
    outputs = {}
    # Deliberately bounded initial slice: one narration file per job.
    for name in ['inventory.json', 'review.md', 'transcript-0001.json', 'brief.md', 'result-manifest.json']:
        key = prefix + name
        outputs[name] = {'uri': f's3://{bucket}/{key}', 'put_url': client.generate_presigned_url(
            'put_object', Params={'Bucket': bucket, 'Key': key}, ExpiresIn=3600)}
    plan = {'run_id': run_id, 'inputs': inputs, 'outputs': outputs,
            'deepgram_gateway_url': state['deepgram_gateway_url'],
            'pinecone_gateway_url': state['pinecone_gateway_url']}
    if publish_box:
        plan['box'] = {'gateway': state['box_gateway_url'], 'folder_id': state['box_folder_id']}
    with plan_path.open('x') as stream:
        json.dump(plan, stream)
    print('Published input manifest:', f's3://{bucket}/{prefix}input-manifest.json')
    print('Transfer plan expires in one hour; keep it private.')


def work(plan_path):
    import agent
    plan = json.loads(plan_path.read_text())
    with tempfile.TemporaryDirectory(prefix='archive-job-') as temp:
        root = Path(temp)
        session, output = root / 'session', root / 'output'
        for item in plan['inputs']:
            target = session / item['path']
            if not target.resolve().is_relative_to(session.resolve()):
                raise ValueError('Unsafe input path')
            content = request(item['get_url'])
            if hashlib.sha256(content).hexdigest() != item['sha256']:
                raise ValueError('Input checksum mismatch')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        data = agent.run(session, output, plan['deepgram_gateway_url'], max_files=1, max_minutes=1)
        if data['transcription_attempts'] != 1 or not (output / 'transcript-0001.json').exists():
            raise ValueError('No successful transcription; results not committed')
        agent.brief(output)
        artifacts = []
        for file in sorted(output.iterdir()):
            payload = file.read_bytes()
            destination = plan['outputs'][file.name]
            request(destination['put_url'], payload, 'PUT')
            artifacts.append({'uri': destination['uri'], 'sha256': hashlib.sha256(payload).hexdigest()})
        # Commit durable artifacts before indexing; indexing can be replayed separately.
        result = {'run_id': plan['run_id'], 'artifacts': artifacts, 'status': 'artifacts-published'}
        request(plan['outputs']['result-manifest.json']['put_url'], json.dumps(result).encode(), 'PUT')
        transcript = json.loads((output / 'transcript-0001.json').read_text())
        doc = {'_id': plan['run_id'] + '-narration', 'content': transcript['transcript'],
               'source_path': transcript['source'], 'source_sha256': transcript['sha256'],
               'transcript_uri': plan['outputs']['transcript-0001.json']['uri'],
               'run_id': plan['run_id'], 'verification_status': 'machine-unverified'}
        pinecone(plan['pinecone_gateway_url'], 'upsert', {'documents': [doc]})
        print('Published Tigris results and indexed narration in Pinecone:', plan['run_id'])
        if plan.get('box'):
            from box_publish import publish
            receipt = publish(plan['box']['gateway'], plan['box']['folder_id'], output / 'brief.md')
            print('Published Box review:', json.dumps(receipt))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare', 'work', 'search'])
    parser.add_argument('path', help='Session for prepare; private plan for work; query for search')
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--publish-box', action='store_true', help='Publish the generated brief to the configured Box project folder')
    args = parser.parse_args()
    if args.command == 'prepare':
        if args.plan is None:
            parser.error('--plan is required')
        prepare(Path(args.path), args.plan, args.publish_box)
    elif args.command == 'work':
        work(Path(args.path))
    else:
        state = json.loads(Path('local/hackmas/connection.json').read_text())
        print(json.dumps(pinecone(state['pinecone_gateway_url'], 'search', {'top_k': 5,
            'score_by': [{'type': 'text', 'fields': ['content'], 'query': args.path}],
            'include_fields': ['content', 'source_path', 'transcript_uri', 'verification_status']}), indent=2))
