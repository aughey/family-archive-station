"""Relative sharpness of a native-resolution central crop, before JPEG preview."""


def measure_focus(image):
    import numpy as np

    width, height = min(512, image.width), min(512, image.height)
    if min(width, height) < 3:
        return None
    x, y = (image.width-width)//2, (image.height-height)//2
    with image.crop((x, y, x+width, y+height)) as crop:
        with crop.convert("L") as gray:
            pixels = np.asarray(gray, dtype=np.float32)
    # Signed four-neighbour Laplacian. Exclude the boundary rather than padding
    # it, so the crop edge cannot create artificial contrast. No resampling.
    laplacian = (pixels[:-2, 1:-1] + pixels[2:, 1:-1]
                 + pixels[1:-1, :-2] + pixels[1:-1, 2:]
                 - 4*pixels[1:-1, 1:-1])
    return dict(score=float(np.var(laplacian, dtype=np.float64)),
                roi=dict(x=x, y=y, width=width, height=height))
