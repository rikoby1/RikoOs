"""Decode bottom-up BI_RLE8 runs into top-down palette indices."""


def decode(data, width, height):
    if not 0 < width <= 4096 or not 0 < height <= 4096:
        raise ValueError("RLE8 extent outside the supported range")
    if len(data) > 4 * width * height + 2:
        raise ValueError("RLE8 packet exceeds the frame budget")
    pixels = bytearray(width * height)
    cursor = x = y = 0
    while cursor + 2 <= len(data):
        count, value = data[cursor:cursor + 2]
        cursor += 2
        if count:
            run = bytes([value]) * count
        elif value == 0:
            if y == height:
                raise ValueError("RLE8 row marker after the last row")
            x, y = 0, y + 1
            continue
        elif value == 1:
            if cursor != len(data):
                raise ValueError("Trailing bytes after RLE8 end marker")
            return bytes(pixels)
        elif value == 2:
            if cursor + 2 > len(data):
                raise ValueError("Truncated RLE8 delta")
            x += data[cursor]
            y += data[cursor + 1]
            cursor += 2
            if x >= width or y >= height:
                raise ValueError("RLE8 delta outside the frame")
            continue
        else:
            end = cursor + value
            aligned = end + (value & 1)
            if aligned > len(data):
                raise ValueError("Truncated RLE8 absolute run")
            if end != aligned and data[end] != 0:
                raise ValueError("Invalid RLE8 absolute padding")
            run = data[cursor:end]
            cursor = aligned
        if y >= height or x + len(run) > width:
            raise ValueError("RLE8 run outside the frame")
        offset = (height - 1 - y) * width + x
        pixels[offset:offset + len(run)] = run
        x += len(run)
    raise ValueError("Missing RLE8 end marker")
