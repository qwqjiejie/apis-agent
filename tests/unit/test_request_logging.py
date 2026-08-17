from types import SimpleNamespace

from starlette.datastructures import URL

from app.api.main import _request_log_path


def test_request_log_path_omits_scheme_host_and_port():
    request = SimpleNamespace(
        url=URL("http://0.0.0.0:8081/api/v1/rag/documents?pageNum=1&pageSize=50")
    )

    assert _request_log_path(request) == "/api/v1/rag/documents?pageNum=1&pageSize=50"


def test_request_log_path_keeps_plain_path_without_query():
    request = SimpleNamespace(url=URL("http://0.0.0.0:8081/api/v1/rag/tasks"))

    assert _request_log_path(request) == "/api/v1/rag/tasks"
