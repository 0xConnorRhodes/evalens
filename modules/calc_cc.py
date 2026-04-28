import math


def calc_cc_summary(rows):
    camera_licenses = sum(r["total_streams"] for r in rows)
    total_stream_units = sum(r["total_streams"] * r["stream_units"] for r in rows)
    cc700_count = math.ceil(total_stream_units / 50)
    return {
        "camera_licenses": camera_licenses,
        "cc700_16tb": cc700_count,
    }
