import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from agstoolbox.core.gh import list_releases as releases_module


def make_response(status, data):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(data).encode('utf-8')
    response.url = 'https://api.github.com/repos/adventuregamestudio/ags/releases?per_page=100'
    return response


@pytest.fixture
def release_data():
    path = Path(__file__).parent / 'resources' / 'gh_releases.json'
    return json.loads(path.read_text(encoding='utf-8'))


@pytest.mark.parametrize('failure', [requests.Timeout(), requests.ConnectionError(),
                                     make_response(503, {'message': 'unavailable'})])
def test_list_releases_retries_transient_failure(monkeypatch, release_data, failure):
    get = Mock(side_effect=[failure, make_response(200, release_data)])
    monkeypatch.setattr(requests, 'get', get)
    sleep = Mock()
    monkeypatch.setattr('time.sleep', sleep)
    releases = releases_module.list_releases()
    assert len(releases) == 93
    assert get.call_count == 2
    sleep.assert_called_once_with(1)
    assert all(call.kwargs.get('timeout') == 10 for call in get.call_args_list)


def test_list_releases_reports_exhausted_retry(monkeypatch):
    get = Mock(side_effect=requests.Timeout())
    monkeypatch.setattr(requests, 'get', get)
    sleep = Mock()
    monkeypatch.setattr('time.sleep', sleep)
    with pytest.raises(RuntimeError, match='Could not fetch AGS Editor releases from GitHub'):
        releases_module.list_releases()
    assert get.call_count == 3
    assert [call.args for call in sleep.call_args_list] == [(1,), (2,)]


@pytest.mark.parametrize('status', [403, 404, 429])
def test_list_releases_reports_non_transient_http_error_without_retry(monkeypatch, status):
    get = Mock(return_value=make_response(status, {'message': 'request rejected'}))
    monkeypatch.setattr(requests, 'get', get)
    with pytest.raises(RuntimeError, match=f'HTTP {status}'):
        releases_module.list_releases()
    assert get.call_count == 1


def test_list_releases_reports_unexpected_response(monkeypatch):
    get = Mock(return_value=make_response(200, {'message': 'unexpected response'}))
    monkeypatch.setattr(requests, 'get', get)
    with pytest.raises(RuntimeError, match='unexpected release data'):
        releases_module.list_releases()
    assert get.call_count == 1


def test_list_releases_accepts_empty_success(monkeypatch):
    get = Mock(return_value=make_response(200, []))
    monkeypatch.setattr(requests, 'get', get)
    assert releases_module.list_releases() == []
    assert get.call_count == 1


def test_list_releases_reports_persistent_server_error(monkeypatch):
    get = Mock(return_value=make_response(503, {'message': 'unavailable'}))
    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr('time.sleep', lambda _: None)
    with pytest.raises(releases_module.ReleaseFetchError, match='HTTP 503'):
        releases_module.list_releases()
    assert get.call_count == 3


def test_list_releases_reports_invalid_json(monkeypatch):
    response = make_response(200, [])
    response._content = b'<html>unexpected body</html>'
    monkeypatch.setattr(requests, 'get', Mock(return_value=response))
    with pytest.raises(releases_module.ReleaseFetchError, match='unexpected release data'):
        releases_module.list_releases()


def test_download_thread_signals_failure_without_success(monkeypatch):
    from agstoolbox.at_tasks import ToolsUpdateThreadDownloads

    monkeypatch.setattr(requests, 'get', Mock(return_value=make_response(403, {})))
    thread = ToolsUpdateThreadDownloads()
    failures = []
    finished = []
    thread.update_failed.connect(failures.append)
    thread.update_ended.connect(lambda: finished.append(True))
    thread.run()
    assert len(failures) == 1
    assert 'HTTP 403' in failures[0]
    assert finished == []
    assert thread.tools_list is None


def test_cli_reports_release_fetch_failure(monkeypatch, capsys):
    from agstoolbox.core.cmdline.cmdline import cmdline
    from agstoolbox.core.settings.settings import Settings

    monkeypatch.setattr(Settings, 'load', lambda self: None)
    monkeypatch.setattr(requests, 'get', Mock(return_value=make_response(403, {})))
    monkeypatch.setattr(sys, 'argv', ['atbx', 'list', 'editors', '--download'])
    with pytest.raises(SystemExit) as exc_info:
        cmdline(True, 'atbx')
    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert 'Could not fetch AGS Editor releases from GitHub (HTTP 403)' in captured.err
    assert captured.out == ''
