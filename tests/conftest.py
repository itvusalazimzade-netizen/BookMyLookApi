import pytest
from django.test import override_settings
from rest_framework.test import APIClient


@pytest.fixture(autouse=True, scope="session")
def _ensure_test_static_root(tmp_path_factory):
    static_dir = tmp_path_factory.mktemp("staticfiles")
    with override_settings(STATIC_ROOT=static_dir):
        yield


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def auth_client():
    def _auth_client(user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    return _auth_client
