import copy
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import app as routeplaner  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures')


def load_fixture(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return json.load(f)


@pytest.fixture
def example_request():
    """The 14-stop example request, with 'vehicles': 3."""
    return copy.deepcopy(load_fixture('example_request.json'))


@pytest.fixture
def osrm():
    """Replaces OSRM with a recorded table for the example coordinates.

    Requests may use any subset of those coordinates, in any order. Each call's
    coordinates are recorded in osrm.calls.
    """
    table = load_fixture('osrm_example.json')

    def point(coordinate):
        # Match by value, so "51.568" and "51.5680" are the same place.
        return tuple(float(part) for part in coordinate.split(','))

    position = {point(coordinate): i for i, coordinate in enumerate(table['coordinates'])}
    calls = []

    def fake_get(url, *args, **kwargs):
        coordinates = url.split('/driving/')[1].split('?')[0].split(';')
        calls.append(coordinates)
        rows = [position[point(c)] for c in coordinates]
        response = mock.Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            'code': 'Ok',
            'durations': [[table['durations'][a][b] for b in rows] for a in rows],
            'distances': [[table['distances'][a][b] for b in rows] for a in rows],
        }
        return response

    with mock.patch.object(routeplaner.requests, 'get', side_effect=fake_get):
        fake_get.calls = calls
        yield fake_get


@pytest.fixture
def client():
    # Every test starts with fresh rate limit counters.
    routeplaner.limiter.reset()
    return routeplaner.app.test_client()
