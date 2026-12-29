"""One-hop transport doubles. No credentials or network needed."""

import hashlib
import json
from io import BytesIO
from unittest.mock import Mock, call

import pytest

from chess_analytics.hf_parquet import Remote, shard_entry
from chess_analytics.hf_parquet.remote import DATASET, REVISION, read_manifest

JAN = shard_entry("data/year=2013/month=01/train-00000-of-00001.parquet")
TREE = f"https://huggingface.co/api/datasets/{DATASET}/tree/{REVISION}/data/year=2013/month=01"
RESPONSE = {
    "type": "file",
    "path": JAN["path"],
    "size": JAN["bytes"],
    "lfs": {"size": JAN["bytes"], "oid": JAN["lfs_sha256"]},
}
SHARD = JAN | {"bytes": 3, "lfs_sha256": hashlib.sha256(b"abc").hexdigest()}
INVALID_ORIGINS = [
    "https://127.0.0.1",
    "https://[::1]",
    "https://example.invalid",
    "https://user:pass@huggingface.co",
    "https://huggingface.co:444",
    "https://evilhf.co",
    "https://hf.co.evil.com",
    "https://evilhuggingface.co",
    "https://huggingface.co.evil.com",
    "https://huggingface.co.",
    "https://us.aws.cdn.hf.co.",
    "https://evil%2f.huggingface.co",
]


class Response(BytesIO):
    def __init__(self, data=b"", status=200, **headers):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status
        self.headers = headers


def test_discovery():
    second = RESPONSE | {
        "path": JAN["path"].replace("00000", "00001"),
        "lfs": {"oid": JAN["lfs_sha256"]},
    }
    page = Response(
        [second, {"type": "file", "path": "README.md"}],
        Link=f'<{TREE}>; rel="prev", <{TREE}?cursor=x>; rel="next"',
    )
    transport = Mock(side_effect=[page, Response([RESPONSE])])
    first = JAN | {"month": "2013-01"}
    assert Remote(True, transport).discover("2013-01") == [first, first | {"path": second["path"]}]
    assert transport.call_args_list == [call(TREE), call(TREE + "?cursor=x")]
    assert page.closed


@pytest.mark.parametrize(
    "data",
    [
        {},
        [],
        [None],
        [{}],
        b"not JSON",
        [RESPONSE, RESPONSE],
        [RESPONSE | {"lfs": None}],
        [RESPONSE | {"lfs": {"oid": "a"}}],
        [RESPONSE | {"lfs": {"oid": "a" * 64, "size": -1}}],
        [RESPONSE | {"path": "data/year=2013/month=02/a.parquet"}],
        [RESPONSE | {"path": "data/year=2013/month=01/../a.parquet"}],
    ],
)
def test_bad_trees(data):
    with pytest.raises(ValueError):
        Remote(True, lambda _: Response(data)).discover("2013-01")


@pytest.mark.parametrize("url", [TREE, "http://example.invalid/next"])
def test_reject_pagination_loop_and_downgrade(url):
    transport = Mock(return_value=Response([RESPONSE], Link=f'<{url}>; rel="next"'))
    with pytest.raises(ValueError, match=r"pagination|HTTPS"):
        Remote(True, transport).discover("2013-01")
    transport.assert_called_once()


@pytest.mark.parametrize("status", [200, 302])
@pytest.mark.parametrize(
    "origin", [*INVALID_ORIGINS, "https://us.aws.cdn.hf.co", "https://x.huggingface.co"]
)
def test_tree_host_pinning(origin, status):
    url = origin + "/next"
    response = (
        Response([RESPONSE], Link=f'<{url}>; rel="next"')
        if status == 200
        else Response(status=302, Location=url)
    )
    transport = Mock(return_value=response)
    with pytest.raises(ValueError, match="HTTPS"):
        Remote(True, transport).discover("2013-01")
    transport.assert_called_once_with(TREE)
    assert response.closed


def test_relative_pagination_after_pinned_tree_redirect():
    base = "https://HUGGINGFACE.CO:443/tree/first"
    transport = Mock(
        side_effect=[
            Response(status=302, Location=base),
            Response([], Link='<second>; rel="next"'),
            Response([RESPONSE]),
        ]
    )
    assert Remote(True, transport).discover("2013-01") == [JAN | {"month": "2013-01"}]
    assert transport.call_args_list == [
        call(TREE),
        call(base),
        call(base.replace("first", "second")),
    ]


@pytest.mark.parametrize("month", ["2012-12", "2013-00", "2014-13", "2014-1", "2025-10", ""])
def test_bad_month(month):
    with pytest.raises(ValueError, match="YYYY-MM"):
        Remote(True, pytest.fail).discover(month)


def test_external_manifest(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps([JAN]))
    assert read_manifest(path, ["2013-01"]) == {"2013-01": [JAN | {"month": "2013-01"}]}
    with pytest.raises(ValueError, match="empty"):
        read_manifest(path, ["2013-02"])
    for key, value in [
        ("revision", "main"),
        ("dataset", "other"),
        ("mapping_version", 2),
        ("mapping_version", True),
        ("bytes", True),
        ("lfs_sha256", "0" * 63),
    ]:
        path.write_text(json.dumps([JAN | {key: value}]))
        with pytest.raises(ValueError):
            read_manifest(path, ["2013-01"])


def test_network_opt_in(tmp_path):
    remote = Remote(transport=pytest.fail)
    with pytest.raises(ValueError, match="allow-network"):
        remote.discover("2013-01")
    with pytest.raises(ValueError, match="allow-network"):
        remote.download(JAN, tmp_path / "file.parquet")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "cdn",
    [
        "https://us.aws.cdn.hf.co/file?example=1",
        "https://HUGGINGFACE.CO:443/file",
        "https://cdn.huggingface.co/file",
        "https://hf.co/file",
    ],
)
def test_verified_download_after_redirect(tmp_path, cdn):
    url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/{JAN['path']}"
    target = tmp_path / "file.parquet"

    class Chunked(Response):
        def read(self, n):
            assert not target.exists()
            assert next(tmp_path.glob("*.part")).read_bytes() == b"abc"[: self.tell()]
            return super().read(min(n, 1))

    transport = Mock(side_effect=[Response(status=302, Location=cdn), Chunked(b"abc")])
    Remote(True, transport).download(SHARD, target, max_bytes=3)
    assert transport.call_args_list == [call(url), call(cdn)]
    assert target.read_bytes() == b"abc"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (Response(b"abd"), "SHA-256"),
        (Response(b"ab"), "size"),
        (Response(b"abcd", **{"Content-Length": "3"}), "byte cap"),
        (Response(status=206), "HTTP 200"),
        (Response(status=500), "HTTP 200"),
        (Response(status=302, Location="http://cdn.invalid"), "HTTPS"),
        (Response(status=302, Location="file:///tmp/other"), "HTTPS"),
        (Response(status=302, Location="https://user@cdn.invalid"), "HTTPS"),
    ],
)
def test_failed_download(tmp_path, response, error):
    transport = Mock(return_value=response)
    with pytest.raises(ValueError, match=error):
        Remote(True, transport).download(SHARD, tmp_path / "file.parquet")
    transport.assert_called_once()
    assert response.closed and not list(tmp_path.iterdir())


@pytest.mark.parametrize("origin", INVALID_ORIGINS)
def test_download_host_pinning(tmp_path, origin):
    response = Response(status=302, Location=origin + "/file")
    transport = Mock(return_value=response)
    with pytest.raises(ValueError, match="HTTPS"):
        Remote(True, transport).download(SHARD, tmp_path / "file.parquet")
    transport.assert_called_once()
    assert response.closed and not list(tmp_path.iterdir())


def test_redirect_limits_and_caller_cap(tmp_path):
    target = tmp_path / "file.parquet"
    with pytest.raises(ValueError, match="cap"):
        Remote(True, pytest.fail).download(SHARD, target, max_bytes=2)
    with pytest.raises(ValueError, match="loop"):
        Remote(True, lambda url: Response(status=302, Location=url)).download(SHARD, target)
    transport = Mock(side_effect=lambda url: Response(status=302, Location=url + "x"))
    with pytest.raises(ValueError, match="too many"):
        Remote(True, transport).download(SHARD, target)
    assert transport.call_count == 6
    assert not list(tmp_path.iterdir())


def test_tree_bytes_count_toward_run_cap(tmp_path):
    body = json.dumps([RESPONSE]).encode()
    transport = Mock(side_effect=lambda _: Response(body))
    with pytest.raises(ValueError, match="tree response exceeds"):
        Remote(True, transport, len(body) - 1).discover("2013-01")
    client = Remote(True, transport, len(body) + 2)
    client.discover("2013-01")
    with pytest.raises(ValueError, match="byte cap"):
        client.download(SHARD, tmp_path / "file.parquet")
    assert transport.call_count == 2


def test_default_transport_uses_fresh_anonymous_requests(tmp_path, monkeypatch):
    from urllib.request import HTTPSHandler

    cdn = "https://us.aws.cdn.hf.co/redirect"
    requests = []

    def handler(self, request):
        assert not request.has_header("Authorization")
        assert not request.has_header("Proxy-authorization")
        assert not request.has_header("Cookie")
        requests.append(request.full_url)
        if len(requests) == 1:
            return Response(status=302, Location=cdn, **{"Set-Cookie": "session=ignored"})
        return Response(b"abc")

    monkeypatch.setattr(HTTPSHandler, "https_open", handler)
    Remote(allow_network=True).download(SHARD, tmp_path / "file.parquet")
    assert len(requests) == 2 and requests[1] == cdn
