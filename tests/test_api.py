import json

import requests

import app as routeplaner

LEGACY_LEG_KEYS = {'from_event_id', 'to_event_id', 'duration', 'distance',
                   'addressFrom', 'addressTo', 'arrivalFrom', 'arrivalTo'}
V2_STOP_KEYS = {'index', 'address', 'lat', 'lng', 'arrival', 'departure',
                'travelDuration', 'travelDistance'}


def v2_event(event):
    """Converts an example event to /v2: 'lat' and 'lng' numbers, no 'time' or 'penalty'."""
    lng, lat = (float(part) for part in event['latlon'].split(','))
    converted = {key: value for key, value in event.items()
                 if key not in ('time', 'penalty', 'latlon')}
    converted.update(lat=lat, lng=lng)
    return converted


def v2_body(example_request, **changes):
    """The example as a /v2 request, without vehicles."""
    events = [v2_event(event) for event in example_request['events']]
    body = {'events': events}
    body.update(changes)
    return body


def assert_valid_v2_plan(body, response):
    """Checks every stop is served once, on time, with consistent times and totals."""
    events = body['events']
    served = [stop['index'] for route in response['routes'] for stop in route['stops']]
    assert sorted(served) == list(range(len(events)))
    assert response['vehicles'] == len(response['routes'])

    for route in response['routes']:
        stops = route['stops']
        vehicle = {}
        if isinstance(body.get('vehicles'), list):
            vehicle = body['vehicles'][route['vehicle']['index']]
        else:
            assert 'vehicle' not in route
        expected_depot = vehicle.get('depot') or body.get('depot')
        if expected_depot:
            assert stops[0]['travelDuration'] is not None
            depot = route['depot']
            assert (depot['address'], depot['lat'], depot['lng']) == \
                (expected_depot['address'], expected_depot['lat'], expected_depot['lng'])
            assert depot['departure'] * 60 <= stops[0]['arrival'] * 60 + 59 - stops[0]['travelDuration']
            assert depot['return'] * 60 + 59 >= stops[-1]['departure'] * 60 + depot['returnTravelDuration']
            leaves, returns = depot['departure'], depot['return']
        else:
            assert 'depot' not in route
            assert stops[0]['travelDuration'] is None and stops[0]['travelDistance'] is None
            leaves, returns = stops[0]['arrival'], stops[-1]['departure']
        assert vehicle.get('shiftStart', 0) <= leaves
        assert returns <= vehicle.get('shiftEnd', 2880)
        for stop in stops:
            assert V2_STOP_KEYS <= set(stop)
            event = events[stop['index']]
            assert stop['address'] == event['address']
            assert (stop['lat'], stop['lng']) == (event['lat'], event['lng'])
            end = event.get('end', event['start'] + routeplaner.DEFAULT_WINDOW_MINUTES)
            assert event['start'] <= stop['arrival'] <= end
            service = event.get('service', routeplaner.DEFAULT_SERVICE_MINUTES)
            if service == int(service):
                assert stop['departure'] == stop['arrival'] + service
        for previous, stop in zip(stops, stops[1:]):
            # Can't arrive before the previous stop's departure plus the drive.
            assert stop['arrival'] * 60 + 59 >= previous['departure'] * 60 + stop['travelDuration']
        back = route.get('depot', {})
        assert route['totalDuration'] == \
            sum(s['travelDuration'] or 0 for s in stops) + back.get('returnTravelDuration', 0)
        assert route['totalDistance'] == \
            sum(s['travelDistance'] or 0 for s in stops) + back.get('returnTravelDistance', 0)


def test_planning_is_rate_limited_per_client(client, monkeypatch):
    monkeypatch.setitem(routeplaner.app.config, 'RATE_LIMIT', '2 per minute')

    statuses = [client.post('/v2', json={}).status_code for _ in range(3)]
    other_client = client.post('/v2', json={}, environ_base={'REMOTE_ADDR': '10.0.0.2'})

    assert statuses == [400, 400, 429]
    limited = client.post('/v2', json={})
    assert limited.get_json()['error'] == 'Too many requests'
    assert int(limited.headers['Retry-After']) > 0
    assert other_client.status_code == 400
    # POST / shares the same limit.
    assert client.post('/', json={}).status_code == 429


def test_rate_limit_can_be_switched_off(client, monkeypatch):
    monkeypatch.setitem(routeplaner.app.config, 'RATE_LIMIT', '')

    statuses = {client.post('/v2', json={}).status_code for _ in range(30)}

    assert statuses == {400}


def test_requests_are_capped_in_size(client, osrm, example_request, monkeypatch):
    monkeypatch.setitem(routeplaner.app.config, 'MAX_EVENTS', 5)
    body = v2_body(example_request, vehicles=[{}] * 6)

    response = client.post('/v2', json=body)

    assert response.status_code == 400
    assert response.get_json()['details'] == ['vehicles may list at most 5 vehicles',
                                              'events may hold at most 5 stops per request']
    assert client.post('/', json=example_request).status_code == 400
    assert osrm.calls == []


def test_v2_plans_a_single_stop_without_osrm(client, osrm, example_request):
    body = v2_body({'events': [example_request['events'][0]]})

    response = client.post('/v2', json=body)

    assert response.status_code == 200
    result = response.get_json()
    assert result['vehicles'] == 1
    assert [stop['index'] for stop in result['routes'][0]['stops']] == [0]
    assert osrm.calls == []


def test_v2_plans_a_single_stop_from_a_depot(client, osrm, example_request):
    body = v2_body({'events': [example_request['events'][0]]}, depot=LEIPZIG_HBF)

    result = client.post('/v2', json=body).get_json()

    assert_valid_v2_plan(body, result)
    assert len(osrm.calls) == 1


# POST / keeps its original response format.

def test_legacy_format_unchanged(client, osrm, example_request):
    response = client.post('/', json=example_request)

    assert response.status_code == 200
    body = response.get_json()
    assert body['vehicles'] == 3
    served = set()
    for legs in body['routes'].values():
        for leg in legs:
            assert set(leg) == LEGACY_LEG_KEYS
            served.update((leg['from_event_id'], leg['to_event_id']))
    assert served == {event['id'] for event in example_request['events']}


def test_legacy_fetches_osrm_once_when_retrying(client, osrm, example_request):
    example_request['vehicles'] = 1

    response = client.post('/', json=example_request)

    assert response.get_json()['vehicles'] == 3
    assert len(osrm.calls) == 1


# POST /v2

def test_v2_plans_example(client, osrm, example_request):
    body = v2_body(example_request)

    response = client.post('/v2', json=body)

    assert response.status_code == 200
    result = response.get_json()
    assert result['vehicles'] == 3
    assert_valid_v2_plan(body, result)


def test_v2_echoes_id_and_metadata_and_allows_neither(client, osrm, example_request):
    body = v2_body(example_request)
    events = body['events']
    events[0]['metadata'] = {'customer': 'A', 'tags': ['vip']}
    events[1]['metadata'] = [1, 2, 3]
    events[2]['metadata'] = 'plain string'
    del events[3]['id']
    del events[4]['id']
    events[4]['metadata'] = {'ref': 'no-id'}

    result = client.post('/v2', json=body).get_json()

    stops = {stop['index']: stop for route in result['routes'] for stop in route['stops']}
    assert stops[0]['metadata'] == {'customer': 'A', 'tags': ['vip']}
    assert stops[1]['metadata'] == [1, 2, 3]
    assert stops[2]['metadata'] == 'plain string'
    assert 'id' not in stops[3] and 'metadata' not in stops[3]
    assert stops[4]['metadata'] == {'ref': 'no-id'} and 'id' not in stops[4]
    assert stops[5]['id'] == events[5]['id'] and 'metadata' not in stops[5]


def test_v2_end_defaults_to_start_plus_15(client, osrm, example_request):
    body = v2_body(example_request)
    for event in body['events']:
        del event['end']

    result = client.post('/v2', json=body).get_json()

    # Every arrival is checked against start + 15 minutes.
    assert_valid_v2_plan(body, result)
    model = routeplaner.create_data_model(body['events'])
    assert all(end - start == 15 * 60 for start, end in model['time_windows'][1:])


def test_v2_fractional_service_minutes(client, osrm, example_request):
    body = v2_body(example_request)
    for event in body['events']:
        event['service'] = 7.5

    result = client.post('/v2', json=body).get_json()

    assert_valid_v2_plan(body, result)
    for route in result['routes']:
        for stop in route['stops']:
            assert stop['departure'] in (stop['arrival'] + 7, stop['arrival'] + 8)


def test_v2_tries_requested_vehicles_first(client, osrm, example_request):
    result = client.post('/v2', json=v2_body(example_request, vehicles=5)).get_json()

    assert result['vehicles'] == 5


def test_v2_and_legacy_format_the_same_plan(osrm, example_request):
    model = routeplaner.create_data_model(v2_body(example_request)['events'])
    routes = routeplaner.plan(model)

    legacy = list(routeplaner.legacy_routes(model, routes).values())
    v2 = [routeplaner.v2_route(model, stops) for stops in routes]

    for legs, route in zip(legacy, v2):
        stops = route['stops']
        ids = [legs[0]['from_event_id']] + [leg['to_event_id'] for leg in legs]
        assert ids == [stop['id'] for stop in stops]
        assert [legs[0]['arrivalFrom']] + [leg['arrivalTo'] for leg in legs] == \
            [stop['arrival'] for stop in stops]
        assert sum(leg['duration'] for leg in legs) == route['totalDuration']


LEIPZIG_HBF = {'address': 'Willy-Brandt-Platz 5, 04109 Leipzig', 'lat': 51.3455, 'lng': 12.3826}


def test_v2_depot_starts_and_ends_every_route(client, osrm, example_request):
    body = v2_body(example_request, depot=dict(LEIPZIG_HBF, metadata={'name': 'HQ'}))

    response = client.post('/v2', json=body)

    assert response.status_code == 200
    result = response.get_json()
    assert_valid_v2_plan(body, result)
    # The depot is sent to OSRM as the first location.
    assert osrm.calls[0][0] == '12.3826,51.3455'
    for route in result['routes']:
        depot = route['depot']
        assert depot['address'] == LEIPZIG_HBF['address']
        assert (depot['lat'], depot['lng']) == (LEIPZIG_HBF['lat'], LEIPZIG_HBF['lng'])
        assert depot['metadata'] == {'name': 'HQ'}
        assert depot['returnTravelDuration'] > 0 and depot['returnTravelDistance'] > 0


def test_v2_depot_times_are_exact(osrm, example_request):
    events = v2_body(example_request)['events']
    model = routeplaner.create_data_model(events, LEIPZIG_HBF)
    # Machern (10:00-11:00), then Großpösna (12:00-13:00).
    route = routeplaner.v2_route(model, [1, 3])

    to_first, between, back = model['travel'][0][1], model['travel'][1][3], model['travel'][3][0]
    assert route['stops'][0]['travelDuration'] == to_first
    assert route['stops'][0]['arrival'] == 600
    assert route['depot']['departure'] == (600 * 60 - to_first) // 60
    assert route['stops'][1]['arrival'] == 720
    assert route['depot']['return'] == (720 * 60 + 3600 + back) // 60
    assert route['totalDuration'] == to_first + between + back


def test_v2_depot_drive_counts_from_midnight(osrm, example_request):
    events = v2_body(example_request)['events']
    events[7]['start'] = 0   # Herzberg, about 80 minutes from the depot
    model = routeplaner.create_data_model(events, LEIPZIG_HBF)

    route = routeplaner.v2_route(model, [8])

    assert route['depot']['departure'] == 0
    assert route['stops'][0]['arrival'] == model['travel'][0][8] // 60


def test_v2_rejects_unreachable_depot_without_planning(client, osrm, example_request, monkeypatch):
    fake_get = routeplaner.requests.get

    def cut_off_first_event(url, *args, **kwargs):
        response = fake_get(url, *args, **kwargs)
        table = response.json.return_value
        table['durations'][0][1] = None   # depot -> events[0]
        return response
    monkeypatch.setattr(routeplaner.requests, 'get', cut_off_first_event)
    plan_calls = []
    monkeypatch.setattr(routeplaner, 'plan', lambda *args: plan_calls.append(args))

    response = client.post('/v2', json=v2_body(example_request, depot=LEIPZIG_HBF))

    assert response.status_code == 422
    assert response.get_json()['details'] == ['events[0]']
    assert plan_calls == []


TORGAU = {'address': 'Markt 1, 04860 Torgau', 'lat': 51.5603, 'lng': 13.0067}
DELITZSCH = {'address': 'Markt 3, 04509 Delitzsch', 'lat': 51.5258, 'lng': 12.3393}


def served_by(result):
    """Maps each used vehicle's index in the request to its stops' event indexes."""
    return {route['vehicle']['index']: [stop['index'] for stop in route['stops']]
            for route in result['routes']}


def test_v2_vehicle_list_uses_fewest_vehicles(client, osrm, example_request):
    vehicles = [{'depot': LEIPZIG_HBF, 'metadata': {'plate': 'L-%d' % i}} for i in range(6)]
    body = v2_body(example_request, vehicles=vehicles)

    response = client.post('/v2', json=body)

    assert response.status_code == 200
    result = response.get_json()
    assert_valid_v2_plan(body, result)
    assert result['vehicles'] == 3
    for route in result['routes']:
        index = route['vehicle']['index']
        assert route['vehicle']['metadata'] == {'plate': 'L-%d' % index}


def test_v2_vehicle_list_picks_the_closest_depot(client, osrm, example_request):
    herzberg = example_request['events'][7]        # 28 min from Torgau, 80 from Leipzig
    wiedemar = example_request['events'][3]        # 15 min from Delitzsch, 36 from Leipzig
    vehicles = [{'depot': LEIPZIG_HBF}, {'depot': TORGAU}, {'depot': DELITZSCH}]

    for event, closest in ((herzberg, 1), (wiedemar, 2)):
        body = v2_body({'events': [event]}, vehicles=vehicles)
        result = client.post('/v2', json=body).get_json()

        assert_valid_v2_plan(body, result)
        assert served_by(result) == {closest: [0]}


def test_v2_vehicle_list_respects_shifts(client, osrm, example_request):
    herzberg = example_request['events'][7]        # 14:00-15:00
    # Torgau is closest, but its shift ends before the stop could be served.
    vehicles = [{'depot': TORGAU, 'shiftStart': 420, 'shiftEnd': 840},
                {'depot': LEIPZIG_HBF, 'shiftStart': 720, 'shiftEnd': 1080}]
    body = v2_body({'events': [herzberg]}, vehicles=vehicles)

    result = client.post('/v2', json=body).get_json()

    assert_valid_v2_plan(body, result)
    assert served_by(result) == {1: [0]}


def test_v2_vehicle_list_shift_start_delays_first_arrival(osrm, example_request):
    events = v2_body(example_request)['events']
    model = routeplaner.create_data_model(events, fleet=[{'shiftStart': 615}])

    route = routeplaner.v2_route(model, [1], 0)

    # Without a depot, the vehicle starts at the stop itself, at shift start.
    assert route['stops'][0]['arrival'] == 615
    assert 'depot' not in route


def test_v2_vehicle_list_mixes_own_and_shared_depots(client, osrm, example_request):
    vehicles = [{'depot': TORGAU}, {}, {}, {}]
    body = v2_body(example_request, depot=LEIPZIG_HBF, vehicles=vehicles)

    result = client.post('/v2', json=body).get_json()

    assert_valid_v2_plan(body, result)
    depots = {route['vehicle']['index']: route['depot']['address'] for route in result['routes']}
    for index, address in depots.items():
        assert address == (TORGAU if index == 0 else LEIPZIG_HBF)['address']


def test_v2_vehicle_list_without_any_depot(client, osrm, example_request):
    body = v2_body(example_request, vehicles=[{}, {}, {}, {}, {}])

    result = client.post('/v2', json=body).get_json()

    assert_valid_v2_plan(body, result)
    assert result['vehicles'] == 3


def test_v2_vehicle_list_too_small_names_unserved_events(client, osrm, example_request):
    # Three stops share the 10:00 slot, so two vehicles can't serve them all.
    body = v2_body(example_request, vehicles=[{'depot': LEIPZIG_HBF}, {'depot': LEIPZIG_HBF}])

    response = client.post('/v2', json=body)

    assert response.status_code == 422
    details = response.get_json()['details']
    assert details and all(name.startswith('events[') for name in details)


def test_v2_rejects_invalid_vehicle_list(client, osrm, example_request):
    vehicles = ['truck', {'depot': {}}, {'shiftStart': 2000}, {'shiftStart': 600, 'shiftEnd': 500}]

    response = client.post('/v2', json=v2_body(example_request, vehicles=vehicles))

    assert response.status_code == 400
    assert response.get_json()['details'] == [
        'vehicles[0] must be an object',
        'vehicles[1].depot.address is required',
        'vehicles[1].depot.lat is required, a number from -90 to 90',
        'vehicles[1].depot.lng is required, a number from -180 to 180',
        'vehicles[2].shiftStart must be in minutes since midnight (0-1440)',
        'vehicles[3].shiftEnd must be no earlier than shiftStart',
    ]
    assert client.post('/v2', json=v2_body(example_request, vehicles=[])).get_json()['details'] == \
        ['vehicles must not be an empty list']


def test_v2_rejects_invalid_depot(client, osrm, example_request):
    assert client.post('/v2', json=v2_body(example_request, depot='HQ')).get_json()['details'] == \
        ['depot must be an object']
    assert client.post('/v2', json=v2_body(example_request, depot={})).get_json()['details'] == \
        ['depot.address is required', 'depot.lat is required, a number from -90 to 90',
         'depot.lng is required, a number from -180 to 180']


def test_v2_rejects_invalid_requests(client, osrm, example_request):
    body = v2_body(example_request, vehicles=0)
    del body['events'][0]['start']
    body['events'][1]['lat'] = '51.36'
    body['events'][1]['lng'] = 200
    body['events'][2]['address'] = ' '
    body['events'][3]['end'] = body['events'][3]['start'] - 1
    body['events'][4]['service'] = -5

    response = client.post('/v2', json=body)

    assert response.status_code == 400
    assert response.get_json()['details'] == [
        'vehicles must be a whole number from 1 to 100, or a list of vehicles',
        'events[0].start is required, in minutes since midnight (0-1440)',
        'events[1].lat is required, a number from -90 to 90',
        'events[1].lng is required, a number from -180 to 180',
        'events[2].address is required',
        'events[3].end must be a number from start to 2880 (the end of the next day)',
        'events[4].service must be a number of minutes from 0 to 1440',
    ]
    assert osrm.calls == []


def test_v2_rejects_numbers_that_would_break_planning(client, osrm, example_request):
    # Python's JSON parser accepts NaN and Infinity, so they must be caught by validation.
    body = v2_body(example_request, vehicles=float('nan'))
    body['events'][0]['end'] = float('inf')
    body['events'][1]['service'] = 1e300
    body['events'][2]['lat'] = float('nan')

    response = client.post('/v2', data=json.dumps(body), content_type='application/json')

    assert response.status_code == 400
    assert response.get_json()['details'] == [
        'vehicles must be a whole number from 1 to 100, or a list of vehicles',
        'events[0].end must be a number from start to 2880 (the end of the next day)',
        'events[1].service must be a number of minutes from 0 to 1440',
        'events[2].lat is required, a number from -90 to 90',
    ]
    assert client.post('/v2', json=v2_body(example_request, vehicles=101)).status_code == 400
    assert osrm.calls == []


def test_v2_accepts_a_whole_vehicle_count_sent_as_float(client, osrm, example_request):
    response = client.post('/v2', json=v2_body(example_request, vehicles=3.0))
    assert response.status_code == 200


def test_tiny_coordinates_are_sent_to_osrm_without_exponent(osrm, example_request):
    assert routeplaner.osrm_coordinate({'lat': 1e-7, 'lng': -0.5}) == '-0.5,0'
    assert routeplaner.osrm_coordinate({'lat': 51.3455, 'lng': 12.3826}) == '12.3826,51.3455'


def test_planning_gives_up_after_the_time_budget(osrm, example_request, monkeypatch):
    model = routeplaner.create_data_model([v2_event(e) for e in example_request['events']])
    monkeypatch.setattr(routeplaner, 'PLAN_TIME_BUDGET', -1)
    assert routeplaner.plan(model) is None


def test_errors_are_json(client, osrm, example_request, monkeypatch):
    assert client.get('/v2').get_json() == {'error': 'Method Not Allowed'}
    assert client.post('/nope').get_json() == {'error': 'Not Found'}
    assert client.post('/v2', data='x' * (3 * 1024 * 1024)).status_code == 413

    def broken(*args, **kwargs):
        raise RuntimeError('solver crashed')
    monkeypatch.setattr(routeplaner, 'plan', broken)
    response = client.post('/v2', json=v2_body(example_request))
    assert response.status_code == 500
    assert response.get_json() == {'error': 'Internal error while planning'}


def test_legacy_rejects_invalid_requests(client, osrm, example_request):
    assert client.post('/', data='[1, 2]').get_json()['details'] == ['body must be a JSON object']
    del example_request['events'][0]['id']
    example_request['events'][1]['latlon'] = 12
    example_request['vehicles'] = 2.5

    response = client.post('/', json=example_request)

    assert response.status_code == 400
    assert response.get_json()['details'] == [
        'vehicles must be a whole number from 1 to 100',
        'events[0].id is required',
        'events[1].latlon is required, as "longitude,latitude"',
    ]
    assert osrm.calls == []


def test_v2_rejects_non_json_and_empty_events(client, osrm):
    assert client.post('/v2', data='not json').get_json()['details'] == ['body must be a JSON object']
    assert client.post('/v2', json={'events': []}).get_json()['details'] == \
        ['events must be a non-empty list']


def test_v2_reports_osrm_failure(client, example_request, monkeypatch):
    def unavailable(*args, **kwargs):
        raise requests.ConnectionError('connection refused')
    monkeypatch.setattr(routeplaner.requests, 'get', unavailable)

    response = client.post('/v2', json=v2_body(example_request))

    assert response.status_code == 502
    assert 'connection refused' in response.get_json()['error']
