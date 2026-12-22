"""Handler tests: BOM HTTP calls and S3 are faked, so nothing leaves the machine."""
import base64
from io import BytesIO

import pytest
import requests
from botocore.exceptions import ClientError
from PIL import Image

import handler

BUCKET = 'test-bucket'
FRAMES = ['/radar/IDR663.T.202612220300.png', '/radar/IDR663.T.202612220305.png']
NEWER_FRAME = '/radar/IDR663.T.202612220310.png'
LOOP_PAGE = '<html><script>theImageNames = new Array();\n' + ''.join(
    f'theImageNames[{i}] = "{link}";\n' for i, link in enumerate(FRAMES)) + '</script></html>'


def png(colour):
    buffer = BytesIO()
    Image.new('RGBA', (8, 8), colour).save(buffer, 'PNG')
    return buffer.getvalue()


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.puts = 0

    def _get(self, Bucket, Key):
        assert Bucket == BUCKET
        if Key not in self.objects:
            raise ClientError({'Error': {'Code': '404', 'Message': 'Not Found'}}, 'HeadObject')
        return self.objects[Key]

    def head_object(self, Bucket, Key):
        return {'Metadata': self._get(Bucket, Key)['Metadata']}

    def get_object(self, Bucket, Key):
        return {'Body': BytesIO(self._get(Bucket, Key)['Body'])}

    def put_object(self, Bucket, Key, **kwargs):
        assert Bucket == BUCKET
        self.puts += 1
        self.objects[Key] = kwargs


@pytest.fixture
def fake_s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(handler, 's3', fake)
    monkeypatch.setattr(handler, 'CACHE_BUCKET', BUCKET)
    return fake


class FakeBom:
    """Fake BOM website that records the URLs requested."""

    def __init__(self):
        self.page = LOOP_PAGE
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        assert timeout == handler.REQUEST_TIMEOUT
        self.calls.append(url)
        response = requests.Response()
        response.status_code = 200
        if url == handler.PAGE_LINK:
            response._content = self.page.encode()
        elif 'radar_transparencies' in url:
            response._content = png((0, 0, 0, 0))
        else:
            # Give every radar frame its own colour so the GIF frames stay distinct.
            response._content = png((0, 0, 40 * (FRAMES + [NEWER_FRAME]).index(url.replace(handler.BOM_HOST, '')) + 40, 255))
        return response


@pytest.fixture
def bom(monkeypatch):
    fake = FakeBom()
    monkeypatch.setattr(handler, '_overlays', {})
    monkeypatch.setattr(handler.requests, 'get', fake.get)
    return fake


def test_refresh_builds_and_caches_gif(fake_s3, bom):
    result = handler.refresh({}, None)

    assert result == {'updated': True, 'latest_frame': FRAMES[-1]}
    stored = fake_s3.objects[handler.CACHE_KEY]
    assert stored['ContentType'] == 'image/gif'
    assert stored['CacheControl'] == handler.CACHE_CONTROL
    assert stored['Metadata'] == {handler.LATEST_FRAME_META: FRAMES[-1]}
    gif = Image.open(BytesIO(stored['Body']))
    assert gif.format == 'GIF'
    assert gif.n_frames == len(FRAMES)


def test_refresh_skips_when_no_new_frame(fake_s3, bom):
    handler.refresh({}, None)
    bom.calls.clear()

    result = handler.refresh({}, None)

    assert result == {'updated': False, 'latest_frame': FRAMES[-1]}
    assert fake_s3.puts == 1
    assert bom.calls == [handler.PAGE_LINK]        # only the loop page, no image downloads


def test_refresh_rebuilds_when_new_frame_published(fake_s3, bom):
    handler.refresh({}, None)
    newer = NEWER_FRAME
    bom.page = LOOP_PAGE.replace('</script>', f'theImageNames[2] = "{newer}";\n</script>')

    result = handler.refresh({}, None)

    assert result == {'updated': True, 'latest_frame': newer}
    assert fake_s3.puts == 2


def test_static_layers_are_only_fetched_once(fake_s3, bom):
    handler.refresh({}, None)
    fake_s3.objects.clear()
    handler.refresh({}, None)

    assert bom.calls.count(handler.BACKGROUND_LINK) == 1
    assert bom.calls.count(handler.LOCATIONS_LINK) == 1


def test_refresh_raises_when_bom_page_has_no_frames(fake_s3, bom):
    bom.page = '<html><script>var nothing;</script></html>'

    with pytest.raises(handler.RadarUnavailable):
        handler.refresh({}, None)
    assert fake_s3.puts == 0


def test_main_serves_from_cache_without_calling_bom(fake_s3, bom):
    fake_s3.objects[handler.CACHE_KEY] = {'Body': b'GIF89a-cached', 'Metadata': {}}

    response = handler.main({}, None)

    assert bom.calls == []
    assert response['statusCode'] == 200
    assert response['isBase64Encoded'] is True
    assert response['headers']['Content-Type'] == 'image/gif'
    assert base64.b64decode(response['body']) == b'GIF89a-cached'


def test_main_builds_and_caches_when_cache_is_empty(fake_s3, bom):
    response = handler.main({}, None)

    assert response['statusCode'] == 200
    assert base64.b64decode(response['body']) == fake_s3.objects[handler.CACHE_KEY]['Body']
    assert fake_s3.objects[handler.CACHE_KEY]['Metadata'] == {handler.LATEST_FRAME_META: FRAMES[-1]}


def test_main_returns_500_when_cache_empty_and_bom_has_no_frames(fake_s3, bom):
    bom.page = '<html></html>'

    response = handler.main({}, None)

    assert response['statusCode'] == 500
    assert response['headers']['Content-Type'] == 'application/json'
    assert fake_s3.puts == 0
