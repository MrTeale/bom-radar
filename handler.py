import base64
import json
import logging
import os
import re
from io import BytesIO

import boto3
import requests
from botocore.exceptions import ClientError
from bs4 import BeautifulSoup
from PIL import Image

logger = logging.getLogger()
logger.setLevel(logging.INFO)

BOM_HOST = 'https://reg.bom.gov.au'
PAGE_LINK = BOM_HOST + '/products/IDR663.loop.shtml'

# Static layers. These never change, so they are fetched once per container
# and reused across invocations.
BACKGROUND_LINK = BOM_HOST + '/products/radar_transparencies/IDR663.background.png'
TOPOGRAPHY_LINK = BOM_HOST + '/products/radar_transparencies/IDR663.topography.png'
RANGE_LINK = BOM_HOST + '/products/radar_transparencies/IDR663.range.png'
LOCATIONS_LINK = BOM_HOST + '/products/radar_transparencies/IDR663.locations.png'

HEADERS = {
    'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/75.0.3770.142 Safari/537.36'
}
# (connect, read) seconds per request.
REQUEST_TIMEOUT = (5, 15)

# The generated GIF lives in S3 and is served by CloudFront. A scheduled
# invocation of `refresh` keeps it up to date; nothing is built per request.
CACHE_BUCKET = os.environ.get('CACHE_BUCKET')
CACHE_KEY = 'radar.gif'
# BOM publishes a new frame every few minutes, so keep edge/browser copies short-lived.
CACHE_CONTROL = 'public, max-age=60'
# S3 user-metadata key recording the newest radar frame baked into the cached GIF.
LATEST_FRAME_META = 'latest-frame'

s3 = boto3.client('s3')

_overlays = {}


class RadarUnavailable(Exception):
    """The radar frames could not be found on the BOM website."""


def fetch_image(link):
    response = requests.get(link, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    return Image.open(BytesIO(response.content)).convert("RGBA")


def get_overlays():
    if not _overlays:
        _overlays['background'] = fetch_image(BACKGROUND_LINK)
        _overlays['topography'] = fetch_image(TOPOGRAPHY_LINK)
        _overlays['range'] = fetch_image(RANGE_LINK)
        _overlays['locations'] = fetch_image(LOCATIONS_LINK)
    return _overlays


def get_frame_links():
    """Return the radar frame paths listed on the BOM loop page, oldest first."""
    page_response = requests.get(PAGE_LINK, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    page_response.raise_for_status()
    soup = BeautifulSoup(page_response.text, features='html.parser')

    # Find the script tag containing image names
    scripts = soup.find_all("script")
    logger.info(f"Found {len(scripts)} script tags")

    image_names = None
    p = re.compile(r'theImageNames\[[0-9]{1,3}\] = "(.*?)";')

    # Search through all script tags to find the one with theImageNames
    for idx, script in enumerate(scripts):
        if 'theImageNames' in str(script):
            logger.info(f"Found theImageNames in script tag {idx}")
            image_names = script
            break

    if not image_names:
        logger.error("Could not find script tag with theImageNames")
        raise RadarUnavailable("Could not find radar images on BOM website")

    gif_links = p.findall(str(image_names))
    logger.info(f"Found {len(gif_links)} radar images")

    if not gif_links:
        logger.error("No images were found")
        raise RadarUnavailable("No radar images could be processed")

    return gif_links


def build_gif(gif_links):
    """Composite each radar frame over the static layers and return an animated GIF."""
    overlays = get_overlays()

    created_images = []

    for link in gif_links:
        image = fetch_image(BOM_HOST + link)

        new_image = Image.alpha_composite(overlays['background'], overlays['topography'])
        new_image = Image.alpha_composite(new_image, image)
        new_image = Image.alpha_composite(new_image, overlays['range'])
        new_image = Image.alpha_composite(new_image, overlays['locations'])

        created_images.append(new_image)

    logger.info(f"Creating GIF with {len(created_images)} frames")
    buffer = BytesIO()
    created_images[0].save(buffer,
                format='GIF',
                save_all=True,
                append_images=created_images[1:],
                duration=400,
                loop=0)

    return buffer.getvalue()


def _is_missing(error):
    return error.response.get('Error', {}).get('Code') in ('404', 'NoSuchKey', 'NotFound')


def cached_latest_frame():
    """Newest frame already in the cached GIF, or None if nothing is cached."""
    try:
        head = s3.head_object(Bucket=CACHE_BUCKET, Key=CACHE_KEY)
    except ClientError as error:
        if _is_missing(error):
            return None
        raise
    return head.get('Metadata', {}).get(LATEST_FRAME_META)


def read_cache():
    """Cached GIF bytes, or None if nothing is cached."""
    try:
        cached = s3.get_object(Bucket=CACHE_BUCKET, Key=CACHE_KEY)
    except ClientError as error:
        if _is_missing(error):
            return None
        raise
    return cached['Body'].read()


def write_cache(gif, latest_frame):
    s3.put_object(
        Bucket=CACHE_BUCKET,
        Key=CACHE_KEY,
        Body=gif,
        ContentType='image/gif',
        CacheControl=CACHE_CONTROL,
        Metadata={LATEST_FRAME_META: latest_frame},
    )


def refresh(event, context):
    """Scheduled entry point: rebuild the cached GIF when BOM has published a new frame."""
    gif_links = get_frame_links()
    latest_frame = gif_links[-1]

    if cached_latest_frame() == latest_frame:
        logger.info(f"Cache already up to date ({latest_frame})")
        return {"updated": False, "latest_frame": latest_frame}

    gif = build_gif(gif_links)
    write_cache(gif, latest_frame)
    logger.info(f"Cached {len(gif)} bytes ({latest_frame})")
    return {"updated": True, "latest_frame": latest_frame}


def send_gif(gif):
    return {
        "statusCode": 200,
        "body": base64.b64encode(gif).decode('utf-8'),
        "headers": {
            "Content-Type": "image/gif",
            "Cache-Control": CACHE_CONTROL,
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Allow-Methods": "GET, OPTIONS"
        },
        "isBase64Encoded": True
    }


def send_error(message):
    return {
        "statusCode": 500,
        "body": json.dumps({"error": message}),
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "Access-Control-Allow-Origin": "*"
        }
    }


def main(event, context):
    """API Gateway entry point: serve the cached GIF, building it only if the cache is empty."""
    gif = None

    if CACHE_BUCKET:
        try:
            gif = read_cache()
        except ClientError as error:
            logger.warning(f"Could not read cache, generating instead: {error}")

    if gif is None:
        try:
            gif_links = get_frame_links()
            gif = build_gif(gif_links)
        except RadarUnavailable as error:
            return send_error(str(error))
        except (requests.RequestException, OSError) as error:
            logger.error(f"Failed to build radar GIF: {error!r}")
            return send_error("No radar images could be processed")

        if CACHE_BUCKET:
            try:
                write_cache(gif, gif_links[-1])
            except ClientError as error:
                logger.warning(f"Could not write cache: {error}")

    return send_gif(gif)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    response = main({}, None)
    print(response["statusCode"], response["headers"])
