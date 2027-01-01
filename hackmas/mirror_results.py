"""Mirror a completed review bundle to the existing private Tigris archive bucket."""
import argparse
import hashlib
import json
from pathlib import Path

from hackmas.batch import digest, save
from hackmas.cloud import storage


def mirror(bundle, receipt):
    bundle = Path(bundle)
    state = json.loads(Path('local/hackmas/connection.json').read_text(encoding='utf-8'))
    client, bucket = storage(), state['tigris_bucket']
    checksum = digest(bundle)
    key = 'objects/sha256/' + checksum
    client.upload_file(str(bundle), bucket, key, ExtraArgs={'Metadata': {'sha256': checksum}, 'ContentType': 'application/zip'})
    body = client.get_object(Bucket=bucket, Key=key)['Body']
    verified = hashlib.sha256()
    try:
        for chunk in iter(lambda: body.read(1024 * 1024), b''):
            verified.update(chunk)
    finally:
        body.close()
    if verified.hexdigest() != checksum:
        raise ValueError('Tigris read-back checksum mismatch')
    result = {'uri': f's3://{bucket}/{key}', 'sha256': checksum, 'bytes': bundle.stat().st_size,
              'verified': True, 'content': 'Derived transcripts, metadata, analyses and social research; no originals'}
    manifest_key = 'runs/box1-folder1-' + checksum[:24] + '/result-manifest.json'
    payload = json.dumps(result, indent=2).encode()
    client.put_object(Bucket=bucket, Key=manifest_key, Body=payload, ContentType='application/json')
    if client.get_object(Bucket=bucket, Key=manifest_key)['Body'].read() != payload:
        raise ValueError('Tigris manifest read-back mismatch')
    result['manifest_uri'] = f's3://{bucket}/{manifest_key}'
    save(receipt, result)
    print(json.dumps(result))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle')
    parser.add_argument('--receipt', required=True)
    args = parser.parse_args()
    mirror(args.bundle, args.receipt)
