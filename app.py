#!/usr/bin/env python3
# encoding: utf-8
import math
import os
import random
import string
import time

import requests
from flask import Flask
from flask import request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)

# Settings for a public instance; self-hosters can change or switch them off.
# Planning requests per client IP ("" turns the limit off).
app.config['RATE_LIMIT'] = os.environ.get('RATE_LIMIT', '20 per minute;300 per day')
# Most events (and vehicles) one request may plan.
app.config['MAX_EVENTS'] = int(os.environ.get('MAX_EVENTS', '100'))
# Larger bodies get 413; 100 events with generous metadata fit easily.
app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024
# OSRM server for driving times; self-hosters point this at their own.
OSRM_URL = os.environ.get('OSRM_URL', 'https://osrm.microprefix.com').rstrip('/')
# Behind a reverse proxy, trust this many X-Forwarded-For hops so limits apply per visitor
# instead of to the proxy. Leave it 0 without a proxy, or clients could fake their IP.
PROXY_COUNT = int(os.environ.get('PROXY_COUNT', '0'))
if PROXY_COUNT:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=PROXY_COUNT, x_proto=PROXY_COUNT, x_host=PROXY_COUNT)

# Counts live in each worker's memory, so with N gunicorn workers a client can get up to
# N times the limit; point RATE_LIMIT_STORAGE at Redis (redis://...) for exact counts.
limiter = Limiter(get_remote_address, app=app, headers_enabled=True,
                  storage_uri=os.environ.get('RATE_LIMIT_STORAGE', 'memory://'))
# One budget shared by POST / and POST /v2.
planning_limit = limiter.shared_limit(lambda: app.config['RATE_LIMIT'] or '1 per second', scope='planning',
                                      exempt_when=lambda: not app.config['RATE_LIMIT'])

@app.errorhandler(429)
def too_many_requests(error):
    return {'error': 'Too many requests', 'details': [str(error.description)]}, 429

# Every error answers JSON, like the endpoints do, instead of Flask's HTML pages.
@app.errorhandler(HTTPException)
def http_error(error):
    return {'error': error.name}, error.code

@app.errorhandler(Exception)
def unexpected_error(error):
    app.logger.exception('Unexpected error')
    return {'error': 'Internal error while planning'}, 500

# Minutes a vehicle stays at a stop when the event has no 'service' field.
DEFAULT_SERVICE_MINUTES = 60
# Longest service at one stop, in minutes.
MAX_SERVICE_MINUTES = 1440
# Minutes after 'start' that a stop's arrival window closes when the event has no 'end' field.
DEFAULT_WINDOW_MINUTES = 15
# Time values run in seconds since midnight; leave room for service running past midnight.
HORIZON = 2 * 86400
# Latest 'end' of an arrival window, in minutes: the end of the next day.
MAX_END_MINUTES = HORIZON // 60
# Seconds to spend trying vehicle counts; requests no count can serve stop with 422 instead of
# running into the worker timeout.
PLAN_TIME_BUDGET = 60
# Travel time used for pairs OSRM can't route between; larger than the horizon, so never usable.
UNREACHABLE = 10 * 86400
# Cost of using a vehicle from a vehicle list; more than any day's driving, so the
# solver only adds a vehicle when that's the only way to serve the stops.
VEHICLE_COST = 10 ** 7
# Cost of leaving a stop unserved; more than a vehicle, so the solver always prefers serving it.
DROP_PENALTY = 10 ** 9

@app.route('/', methods=['POST'])
@planning_limit
def routeplan():
    # force=True parses the body as JSON even when the client omits the Content-Type header.
    data = request.get_json(force=True, silent=True)
    problems = validate_legacy(data)
    if problems:
        return {'error': 'Invalid request', 'details': problems}, 400
    try:
        model = create_data_model(data['events'])
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        return {'error': 'Routing service unavailable: ' + str(e)}, 502

    routes = plan(model, whole(data.get('vehicles')))
    if routes is None:
        return {'error': 'No routes available'}
    return {'vehicles': len(routes), 'routes': legacy_routes(model, routes)}

@app.route('/v2', methods=['POST'])
@planning_limit
def routeplan_v2():
    data = request.get_json(force=True, silent=True)
    problems = validate_v2(data)
    if problems:
        return {'error': 'Invalid request', 'details': problems}, 400
    fleet = data['vehicles'] if isinstance(data.get('vehicles'), list) else None
    try:
        model = create_data_model(data['events'], data.get('depot'), fleet)
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        return {'error': 'Routing service unavailable: ' + str(e)}, 502

    cut_off = cut_off_stops(model)
    if cut_off:
        return {'error': 'No route between any usable depot and these events',
                'details': event_names(cut_off)}, 422

    if fleet is None:
        routes = plan(model, whole(data.get('vehicles')))
        if routes is None:
            return {'error': 'No plan serves every stop'}, 422
        formatted = [v2_route(model, stops) for stops in routes]
    else:
        routes, dropped = plan_fleet(model)
        if dropped:
            return {'error': 'The vehicles can\'t serve every stop', 'details': event_names(dropped)}, 422
        formatted = [v2_route(model, stops, vehicle) for vehicle, stops in routes]
    return {'vehicles': len(formatted), 'routes': formatted}

def event_names(nodes):
    return ['events[%d]' % (node - 1) for node in nodes]

def cut_off_stops(data):
    """Returns the stops OSRM can't route to or from any vehicle's depot; they can never
    be served. Vehicles without a depot can reach every stop."""
    depots = {start for start, _, _ in vehicle_setups(data)}
    return [stop for stop in data['stops']
            if all(UNREACHABLE in (data['travel'][depot][stop], data['travel'][stop][depot])
                   for depot in depots)]

def validate_v2(data):
    """Returns a list of problems with a /v2 request body; empty when it's valid."""
    if not isinstance(data, dict):
        return ['body must be a JSON object']
    problems = []
    vehicles = data.get('vehicles')
    if isinstance(vehicles, list):
        if not vehicles:
            problems.append('vehicles must not be an empty list')
        elif len(vehicles) > app.config['MAX_EVENTS']:
            problems.append('vehicles may list at most %d vehicles' % app.config['MAX_EVENTS'])
        for i, vehicle in enumerate(vehicles):
            problems += validate_vehicle(vehicle, 'vehicles[%d]' % i)
    elif vehicles is not None and not is_count(vehicles):
        problems.append('vehicles must be a whole number from 1 to %d, or a list of vehicles' % app.config['MAX_EVENTS'])
    if data.get('depot') is not None:
        problems += validate_depot(data['depot'], 'depot')
    events = data.get('events')
    if not isinstance(events, list) or not events:
        return problems + ['events must be a non-empty list']
    if len(events) > app.config['MAX_EVENTS']:
        return problems + ['events may hold at most %d stops per request' % app.config['MAX_EVENTS']]

    for i, event in enumerate(events):
        where = 'events[%d]' % i
        if not isinstance(event, dict):
            problems.append(where + ' must be an object')
            continue
        if not isinstance(event.get('address'), str) or not event['address'].strip():
            problems.append(where + '.address is required')
        problems += coordinate_problems(event, where)
        if not is_minute_of_day(event.get('start')):
            problems.append(where + '.start is required, in minutes since midnight (0-1440)')
        elif 'end' in event and (not is_number(event['end']) or not event['start'] <= event['end'] <= MAX_END_MINUTES):
            problems.append(where + '.end must be a number from start to %d (the end of the next day)' % MAX_END_MINUTES)
        if 'service' in event and (not is_number(event['service']) or not 0 <= event['service'] <= MAX_SERVICE_MINUTES):
            problems.append(where + '.service must be a number of minutes from 0 to %d' % MAX_SERVICE_MINUTES)
    return problems

def validate_legacy(data):
    """Returns a list of problems with a POST / request body; empty when it's valid."""
    if not isinstance(data, dict):
        return ['body must be a JSON object']
    problems = []
    if data.get('vehicles') is not None and not is_count(data['vehicles']):
        problems.append('vehicles must be a whole number from 1 to %d' % app.config['MAX_EVENTS'])
    events = data.get('events')
    if not isinstance(events, list) or not events:
        return problems + ['events must be a non-empty list']
    if len(events) > app.config['MAX_EVENTS']:
        return problems + ['Too many events: at most %d per request' % app.config['MAX_EVENTS']]
    for i, event in enumerate(events):
        where = 'events[%d]' % i
        if not isinstance(event, dict):
            problems.append(where + ' must be an object')
            continue
        if 'id' not in event:
            problems.append(where + '.id is required')
        if not isinstance(event.get('address'), str):
            problems.append(where + '.address is required')
        if not isinstance(event.get('latlon'), str) or len(event['latlon'].split(',')) != 2:
            problems.append(where + '.latlon is required, as "longitude,latitude"')
        if not is_minute_of_day(event.get('start')):
            problems.append(where + '.start is required, in minutes since midnight (0-1440)')
        elif 'end' in event and (not is_number(event['end']) or not event['start'] <= event['end'] <= MAX_END_MINUTES):
            problems.append(where + '.end must be a number from start to %d' % MAX_END_MINUTES)
        if 'service' in event and (not is_number(event['service']) or not 0 <= event['service'] <= MAX_SERVICE_MINUTES):
            problems.append(where + '.service must be a number of minutes from 0 to %d' % MAX_SERVICE_MINUTES)
    return problems

def validate_depot(depot, where):
    if not isinstance(depot, dict):
        return [where + ' must be an object']
    problems = []
    if not isinstance(depot.get('address'), str) or not depot['address'].strip():
        problems.append(where + '.address is required')
    return problems + coordinate_problems(depot, where)

def coordinate_problems(place, where):
    """Checks a /v2 place's 'lat' and 'lng'; callers look addresses up themselves."""
    problems = []
    if not is_number(place.get('lat')) or not -90 <= place['lat'] <= 90:
        problems.append(where + '.lat is required, a number from -90 to 90')
    if not is_number(place.get('lng')) or not -180 <= place['lng'] <= 180:
        problems.append(where + '.lng is required, a number from -180 to 180')
    return problems

def validate_vehicle(vehicle, where):
    if not isinstance(vehicle, dict):
        return [where + ' must be an object']
    problems = []
    if vehicle.get('depot') is not None:
        problems += validate_depot(vehicle['depot'], where + '.depot')
    for field in ('shiftStart', 'shiftEnd'):
        if field in vehicle and not is_minute_of_day(vehicle[field]):
            problems.append('%s.%s must be in minutes since midnight (0-1440)' % (where, field))
    if is_minute_of_day(vehicle.get('shiftStart')) and is_minute_of_day(vehicle.get('shiftEnd')) \
            and vehicle['shiftEnd'] < vehicle['shiftStart']:
        problems.append(where + '.shiftEnd must be no earlier than shiftStart')
    return problems

def is_number(value):
    # JSON may carry NaN and Infinity; they're never valid times or positions.
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

def is_count(value):
    return is_number(value) and value == int(value) and 1 <= value <= app.config['MAX_EVENTS']

def whole(value):
    """A validated vehicle count as int (JSON may send 3.0), or None."""
    return None if value is None else int(value)

def is_minute_of_day(value):
    return is_number(value) and 0 <= value <= 1440

def osrm_coordinate(place):
    """Returns a place's position as OSRM expects it: "lon,lat".

    POST / sends that string as 'latlon'; POST /v2 sends 'lat' and 'lng' numbers.
    """
    if 'latlon' in place:
        return place['latlon']
    return '%s,%s' % (fixed(place['lng']), fixed(place['lat']))

def fixed(number):
    """A coordinate in plain decimal notation: OSRM rejects exponents like 1e-07."""
    return ('%.6f' % number).rstrip('0').rstrip('.')

def plan(data, requested=None):
    """Returns each used vehicle's stops (node numbers) for the first vehicle count that
    serves every stop, or None if none does within PLAN_TIME_BUDGET. All vehicles share
    node 0 as depot."""
    deadline = time.monotonic() + PLAN_TIME_BUDGET
    for vehicles in vehicle_counts(data, requested):
        if time.monotonic() > deadline:
            return None
        routes = planRoute(data, vehicles)
        if routes:
            return routes
    return None

def plan_fleet(data):
    """Plans with the request's vehicle list in a single solve, using as few vehicles as
    possible and then as little driving as possible.

    Returns (routes, dropped): (vehicle number, stops) for each used vehicle, and the
    stops no vehicle could serve.
    """
    setups = vehicle_setups(data)
    return solve(data, [start for start, _, _ in setups], [shift for _, shift, _ in setups],
                 balance=False, vehicle_cost=VEHICLE_COST)

def vehicle_setups(data):
    """Returns (depot node, shift in seconds, depot) for each vehicle of the vehicle list,
    or for the shared depot when there's no list."""
    if data['fleet'] is None:
        return [(0, (0, HORIZON), data['depot_place'])]
    return [(vehicle['node'], vehicle['shift'], vehicle['depot']) for vehicle in data['fleet']]

def can_follow(data, a, b):
    """True if one vehicle can serve node b after node a within both time windows."""
    earliest_departure = data['time_windows'][a][0] + data['service'][a]
    return earliest_departure + data['travel'][a][b] <= data['time_windows'][b][1]

def minimum_vehicles(data):
    """Returns a lower bound on the vehicles needed to serve every stop.

    Stops that can't follow each other in either order need separate vehicles, so any
    group of such mutually incompatible stops is a valid lower bound. Groups are built
    greedily from every starting stop, which keeps the bound safe (never too high) and
    cheap to compute.
    """
    nodes = data['stops']
    incompatible = {a: {b for b in nodes if b != a
                        and not can_follow(data, a, b) and not can_follow(data, b, a)}
                    for a in nodes}
    largest = 1
    for seed in nodes:
        group = [seed]
        for node in sorted(incompatible[seed], key=lambda n: len(incompatible[n]), reverse=True):
            if all(node in incompatible[other] for other in group):
                group.append(node)
        largest = max(largest, len(group))
    return largest

def vehicle_counts(data, requested=None):
    """Yields the vehicle counts to try, in order.

    Counts below the lower bound can't serve every stop, so they're skipped. A
    requested count is tried first, then the search continues upward.
    """
    minimum = minimum_vehicles(data)
    if requested and requested >= minimum:
        yield requested
        minimum = requested + 1
    yield from range(minimum, len(data['addresses']) + 1)

def add_capacity_constraints(routing, vehicle_capacity, demand_evaluator_index):
    """Adds capacity constraint"""
    capacity = 'Capacity'
    routing.AddDimension(
        demand_evaluator_index,
        0,  # null capacity slack
        vehicle_capacity,
        True,  # start cumul to zero
        capacity)

def add_time_window_constraints(routing, manager, data, shifts):
    """Requires arrival inside each stop's window, allowing waiting before it opens, and
    each vehicle's departure and return inside its shift."""
    # Moving from a stop takes its service time plus the drive to the next stop.
    transit_index = routing.RegisterTransitMatrix(data['time_matrix'])
    routing.AddDimension(
        transit_index,
        HORIZON,  # allow waiting at a stop until its window opens
        HORIZON,
        False,  # vehicles may start at any time of day
        'Time')
    time_dimension = routing.GetDimensionOrDie('Time')
    for node in data['stops']:
        start, end = data['time_windows'][node]
        time_dimension.CumulVar(manager.NodeToIndex(node)).SetRange(start, end)
    for vehicle, (start, end) in enumerate(shifts):
        time_dimension.CumulVar(routing.Start(vehicle)).SetRange(start, end)
        time_dimension.CumulVar(routing.End(vehicle)).SetRange(start, end)

def planRoute(data, vehicles):
    """Plans for the given number of vehicles sharing node 0 as depot, balancing the work.

    Returns each used vehicle's stops, or None if any stop was left unserved.
    """
    routes, dropped = solve(data, [0] * vehicles, [(0, HORIZON)] * vehicles, balance=True)
    if dropped:
        return None
    return [stops for _, stops in routes]

def solve(data, starts, shifts, balance, vehicle_cost=0):
    """Runs the solver for vehicles that start and end at the given depot nodes.

    With balance, stops and driving are spread evenly across the vehicles; with a
    vehicle_cost, each used vehicle costs that much, so fewer vehicles are preferred.
    Returns (routes, dropped) as described in plan_fleet.
    """
    # Create the routing index manager.
    manager = pywrapcp.RoutingIndexManager(len(data['travel']), len(starts), starts, starts)

    # Create Routing Model.
    routing = pywrapcp.RoutingModel(manager)

    # Register the driving times directly so the solver evaluates them in C++.
    travel_callback_index = routing.RegisterTransitMatrix(data['travel'])

    # Define cost of each arc.
    routing.SetArcCostEvaluatorOfAllVehicles(travel_callback_index)

    if balance:
        # Add Capacity constraint.
        # [START capacity_constraint]
        demand_evaluator_index = routing.RegisterUnaryTransitVector(data['demands'])
        add_capacity_constraints(routing, len(data['addresses']) // len(starts) + 1,
                                 demand_evaluator_index)
        # [END capacity_constraint]

    add_time_window_constraints(routing, manager, data, shifts)

    if balance:
        # Track driving time per vehicle to balance it across vehicles.
        routing.AddDimension(
            travel_callback_index,
            0,  # no slack
            UNREACHABLE * len(data['travel']),  # no limit on driving time
            True,  # start cumul to zero
            'Driving')
        routing.GetDimensionOrDie('Driving').SetGlobalSpanCostCoefficient(1)

    if vehicle_cost:
        routing.SetFixedCostOfAllVehicles(vehicle_cost)

    for node in data['stops']:
        routing.AddDisjunction([manager.NodeToIndex(node)], DROP_PENALTY)
    # Depot nodes no vehicle starts at would otherwise have to be visited, and the virtual
    # one would let vehicles pass through it with zero travel; switch them off.
    for node in range(len(data['travel'])):
        if node not in data['stops'] and node not in starts:
            index = manager.NodeToIndex(node)
            routing.AddDisjunction([index], 0)
            routing.ActiveVar(index).SetValue(0)

    # Setting first solution heuristic.
    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC)
    search_parameters.local_search_metaheuristic = (
            routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH)
    # Small days solve almost instantly, so scale the search time with the stop count.
    search_parameters.time_limit.FromMilliseconds(
        min(2000, 300 + 50 * len(data['addresses'])))

    # Solve the problem.
    solution = routing.SolveWithParameters(search_parameters)

    if solution:
        return extract_routes(data, manager, routing, solution, len(starts))
    return [], list(data['stops'])

def create_data_model(addresses, depot=None, fleet=None):
    """Fetches driving times and distances from OSRM and builds the solver inputs.

    Node 0 is the shared depot; without one it's virtual, with zero cost to and from
    every stop, so vehicles can start and end anywhere. Nodes 1..n are the stops
    (node i is addresses[i - 1]), followed by the depots of the vehicle list that differ
    from the shared one.
    """
    data = {}

    data['addresses'] = addresses
    data['depot_place'] = depot
    data['stops'] = range(1, len(addresses) + 1)

    # Vehicles without their own depot use the shared one at node 0.
    extra_depots = []
    node_of = {osrm_coordinate(depot): 0} if depot else {}
    data['fleet'] = None
    if fleet is not None:
        data['fleet'] = []
        for vehicle in fleet:
            own = vehicle.get('depot')
            if own and osrm_coordinate(own) not in node_of:
                node_of[osrm_coordinate(own)] = len(addresses) + 1 + len(extra_depots)
                extra_depots.append(own)
            data['fleet'].append({
                'node': node_of[osrm_coordinate(own)] if own else 0,
                'depot': own or depot,
                'shift': (seconds(vehicle.get('shiftStart', 0)),
                          seconds(vehicle['shiftEnd']) if 'shiftEnd' in vehicle else HORIZON),
                'vehicle': vehicle,
            })

    size = len(addresses) + 1 + len(extra_depots)
    data['demands'] = [0] + [1] * len(addresses) + [0] * len(extra_depots)
    # Minutes in the request, whole seconds for the solver.
    data['service'] = [0] + [seconds(location.get('service', DEFAULT_SERVICE_MINUTES))
                             for location in addresses] + [0] * len(extra_depots)
    # 'start' and 'end' are minutes since midnight.
    data['time_windows'] = [(0, HORIZON)] + [
        (seconds(location['start']),
         seconds(location.get('end', location['start'] + DEFAULT_WINDOW_MINUTES)))
        for location in addresses] + [(0, HORIZON)] * len(extra_depots)

    # With a shared depot it's the first location, so OSRM's table already has node numbering.
    places = ([depot] if depot else []) + addresses + extra_depots
    if len(places) == 1:
        # OSRM rejects a table with one location; there is nothing to drive anyway.
        osrm = {'durations': [[0]], 'distances': [[0]]}
    else:
        locations = ';'.join(osrm_coordinate(place) for place in places)
        r = requests.get(OSRM_URL + '/table/v1/driving/' + locations + '?annotations=duration,distance',
                         timeout=10)
        r.raise_for_status()
        osrm = r.json()
        if osrm.get('code') != 'Ok':
            raise ValueError(osrm.get('message', osrm.get('code')))

    # The solver needs integer costs; OSRM returns floats, or null when unreachable.
    travel = [[UNREACHABLE if duration is None else int(round(duration))
               for duration in row] for row in osrm['durations']]
    distance = [[0 if meters is None else meters for meters in row]
                for row in osrm['distances']]

    if depot:
        data['travel'] = travel
        data['distance'] = distance
    else:
        data['travel'] = [[0] * size] + [[0] + row for row in travel]
        data['distance'] = [[0] * size] + [[0] + row for row in distance]
    # Moving on from a node takes its service time plus the drive; depots have no service.
    data['time_matrix'] = [[data['service'][i] + data['travel'][i][j] for j in range(size)]
                           for i in range(size)]
    return data

def seconds(minutes):
    """Converts minutes from the request to the whole seconds the solver needs."""
    return int(round(minutes * 60))

def extract_routes(data, manager, routing, solution, vehicles):
    """Returns (routes, dropped): (vehicle number, stops in visiting order) for each used
    vehicle, and the stops left unserved."""
    dropped = [node for node in data['stops']
               if solution.Value(routing.NextVar(manager.NodeToIndex(node))) == manager.NodeToIndex(node)]

    routes = []
    for vehicle_id in range(vehicles):
        # Skip the depot at both ends.
        stops = []
        index = solution.Value(routing.NextVar(routing.Start(vehicle_id)))
        while not routing.IsEnd(index):
            stops.append(manager.IndexToNode(index))
            index = solution.Value(routing.NextVar(index))
        if stops:
            routes.append((vehicle_id, stops))
    return routes, dropped

def legacy_routes(data, routes):
    """Formats routes for POST /: legs between consecutive stops, keyed by a random plan id."""
    formatted = {}
    for stops in routes:
        arrival = arrival_minutes(data, stops)
        plan = ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))
        if len(stops) == 1:
            event = data['addresses'][stops[0] - 1]
            formatted[plan] = [{'from_event_id': event['id'], 'addressFrom': event['address'],
                                'arrivalFrom': arrival[stops[0]]}]
            continue

        formatted[plan] = []
        for from_node, to_node in zip(stops, stops[1:]):
            from_event = data['addresses'][from_node - 1]
            to_event = data['addresses'][to_node - 1]
            formatted[plan].append({
                'from_event_id': from_event['id'],
                'to_event_id': to_event['id'],
                'duration': data['travel'][from_node][to_node],
                'distance': data['distance'][from_node][to_node],
                'addressFrom': from_event['address'],
                'addressTo': to_event['address'],
                'arrivalFrom': arrival[from_node],
                'arrivalTo': arrival[to_node],
            })
    return formatted

def v2_route(data, stops, vehicle=None):
    """Formats one route for POST /v2: its stops in order, with times and travel.

    vehicle is the route's position in the request's vehicle list, if there is one.
    With a depot, the first stop's travel is from the depot, and the route gets a
    'depot' entry with the departure time and the drive back.
    """
    depot_node, shift, depot = vehicle_setups(data)[vehicle or 0]
    arrival = arrival_seconds(data, stops, depot_node, shift[0])
    formatted = []
    total_duration = total_distance = 0
    for previous, node in zip([depot_node if depot else None] + stops, stops):
        event = data['addresses'][node - 1]
        stop = {
            # Position in the request's events, so stops without an id can be matched up.
            'index': node - 1,
            'address': event['address'],
            'lat': event['lat'],
            'lng': event['lng'],
            'arrival': arrival[node] // 60,
            'departure': (arrival[node] + data['service'][node]) // 60,
            # Driving from the previous stop or the depot; null for a first stop without depot.
            'travelDuration': None,
            'travelDistance': None,
        }
        if previous is not None:
            stop['travelDuration'] = data['travel'][previous][node]
            stop['travelDistance'] = int(round(data['distance'][previous][node]))
            total_duration += stop['travelDuration']
            total_distance += stop['travelDistance']
        for optional in ('id', 'metadata'):
            if optional in event:
                stop[optional] = event[optional]
        formatted.append(stop)

    route = {'stops': formatted}
    if vehicle is not None:
        route['vehicle'] = {'index': vehicle}
        if 'metadata' in data['fleet'][vehicle]['vehicle']:
            route['vehicle']['metadata'] = data['fleet'][vehicle]['vehicle']['metadata']
    if depot:
        first, last = stops[0], stops[-1]
        back = data['travel'][last][depot_node]
        route['depot'] = {
            'address': depot['address'],
            'lat': depot['lat'],
            'lng': depot['lng'],
            # Leave just in time for the first stop; return straight after the last.
            'departure': (arrival[first] - data['travel'][depot_node][first]) // 60,
            'return': (arrival[last] + data['service'][last] + back) // 60,
            'returnTravelDuration': back,
            'returnTravelDistance': int(round(data['distance'][last][depot_node])),
        }
        if 'metadata' in depot:
            route['depot']['metadata'] = depot['metadata']
        total_duration += back
        total_distance += route['depot']['returnTravelDistance']
    route['totalDuration'] = total_duration
    route['totalDistance'] = total_distance
    return route

def arrival_seconds(data, stops, depot_node=0, earliest_departure=0):
    """Returns the earliest arrival at each stop of a route, in seconds since midnight.

    The first stop is reached when its window opens, or as soon as the drive from the
    depot allows when leaving at earliest_departure; each later stop as soon as the
    previous service and the drive allow, but never before its own window opens.
    """
    arrivals = {}
    arrival = None
    for previous, node in zip([None] + stops, stops):
        window_start = data['time_windows'][node][0]
        if previous is None:
            # Without a depot, travel from node 0 is zero.
            arrival = max(window_start, earliest_departure + data['travel'][depot_node][node])
        else:
            ready = arrival + data['service'][previous] + data['travel'][previous][node]
            arrival = max(ready, window_start)
        arrivals[node] = arrival
    return arrivals

def arrival_minutes(data, stops):
    """Same as arrival_seconds, in whole minutes since midnight."""
    return {node: arrival // 60 for node, arrival in arrival_seconds(data, stops).items()}

if __name__ == "__main__":
    # Local development only; production runs under gunicorn (see Dockerfile).
    app.run(host='0.0.0.0', port=8080)
