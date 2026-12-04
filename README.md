# Routeplaner API

This is an API to plan routes for multiple vehicles. 
You send a bunch of locations and, optionally, the number of vehicles to try first.
The software generates routes for the given request.

Request fields:

- `vehicles` (optional): number of vehicles to try first. If it can't serve every stop,
  more vehicles are tried. Without it, the fewest vehicles that serve every stop are used.
- `events[].start`: when the arrival window opens, in minutes since midnight.
- `events[].end` (optional): when the arrival window closes, in minutes since midnight.
  Defaults to `start` + 15.
- `events[].service` (optional): minutes spent at the stop, default 60.
- `events[].time` and `events[].penalty` are currently not used for planning.

The response's `vehicles` is the number of routes returned. Each leg has `arrivalFrom`
and `arrivalTo`: the earliest arrival at its stops, in minutes since midnight.

First install Docker Desktop to use the Dockerfile. Than you need to run:

```bash
docker build -t routeplaner-api .
```

To start the software simply run:

```bash
docker run -p 8080:8080 routeplaner-api
```

Here is an example for the JSON Request:

```json
{
  "vehicles": 3,
  "events": [
    {
      "id": 101,
      "latlon": "12.64,51.36",
      "address": "Ortsmitte, 04827 Machern",
      "time": 1674208800,
      "start": 600,
      "end": 660,
      "penalty": 3600
    },
    {
      "id": 102,
      "latlon": "12.68,51.43",
      "address": "Ortsmitte, 04808 Thallwitz",
      "time": 1674208800,
      "start": 600,
      "end": 660,
      "penalty": 3600
    },
    {
      "id": 103,
      "latlon": "12.46,51.22",
      "address": "Ortsmitte, 04463 Großpösna",
      "time": 1674216000,
      "start": 720,
      "end": 780,
      "penalty": 3600
    },
    {
      "id": 104,
      "latlon": "12.23,51.53",
      "address": "Ortsmitte, 04509 Wiedemar",
      "time": 1674216000,
      "start": 720,
      "end": 780,
      "penalty": 3600
    },
    {
      "id": 105,
      "latlon": "12.23,51.54",
      "address": "Ortsmitte Nord, 04509 Wiedemar",
      "time": 1674223200,
      "start": 840,
      "end": 900,
      "penalty": 3600
    },
    {
      "id": 106,
      "latlon": "12.53,51.34",
      "address": "Ortsmitte, 04451 Borsdorf",
      "time": 1674216000,
      "start": 720,
      "end": 780,
      "penalty": 3600
    },
    {
      "id": 107,
      "latlon": "13.15,51.29",
      "address": "Ortsmitte, 04758 Liebschützberg",
      "time": 1674223200,
      "start": 840,
      "end": 900,
      "penalty": 3600
    },
    {
      "id": 108,
      "latlon": "13.24,51.69",
      "address": "Ortsmitte, 04916 Herzberg (Elster)",
      "time": 1674223200,
      "start": 840,
      "end": 900,
      "penalty": 3600
    },
    {
      "id": 109,
      "latlon": "13.24,51.64",
      "address": "Großrössen, 04895 Falkenberg/Elster",
      "time": 1674230400,
      "start": 960,
      "end": 1020,
      "penalty": 3600
    },
    {
      "id": 110,
      "latlon": "13.25,51.57",
      "address": "Schmerkendorf, 04895 Falkenberg/Elster",
      "time": 1674230400,
      "start": 960,
      "end": 1020,
      "penalty": 3600
    },
    {
      "id": 111,
      "latlon": "12.57,51.25",
      "address": "Ortsmitte, 04683 Belgershain",
      "time": 1674230400,
      "start": 960,
      "end": 1020,
      "penalty": 3600
    },
    {
      "id": 112,
      "latlon": "13.22,51.46",
      "address": "Brottewitz, 04895 Mühlberg/Elbe",
      "time": 1674237600,
      "start": 1080,
      "end": 1140,
      "penalty": 3600
    },
    {
      "id": 113,
      "latlon": "13.22,51.65",
      "address": "Gräfendorf, 04916 Herzberg (Elster)",
      "time": 1674237600,
      "start": 1080,
      "end": 1140,
      "penalty": 3600
    },
    {
      "id": 114,
      "latlon": "12.76,51.41",
      "address": "Zschepa, 04808 Lossatal",
      "time": 1674208800,
      "start": 600,
      "end": 660,
      "penalty": 3600
    }
  ]
}
```


The given response looks like this:

```json
{
  "routes": {
    "2P6KX2CZ": [
      {
        "addressFrom": "Ortsmitte, 04827 Machern",
        "addressTo": "Ortsmitte, 04463 Großpösna",
        "arrivalFrom": 600,
        "arrivalTo": 720,
        "distance": 33423.9,
        "duration": 1552,
        "from_event_id": 101,
        "to_event_id": 103
      },
      {
        "addressFrom": "Ortsmitte, 04463 Großpösna",
        "addressTo": "Ortsmitte, 04758 Liebschützberg",
        "arrivalFrom": 720,
        "arrivalTo": 840,
        "distance": 63702,
        "duration": 2993,
        "from_event_id": 103,
        "to_event_id": 107
      },
      {
        "addressFrom": "Ortsmitte, 04758 Liebschützberg",
        "addressTo": "Schmerkendorf, 04895 Falkenberg/Elster",
        "arrivalFrom": 840,
        "arrivalTo": 960,
        "distance": 41348,
        "duration": 2614,
        "from_event_id": 107,
        "to_event_id": 110
      },
      {
        "addressFrom": "Schmerkendorf, 04895 Falkenberg/Elster",
        "addressTo": "Brottewitz, 04895 Mühlberg/Elbe",
        "arrivalFrom": 960,
        "arrivalTo": 1080,
        "distance": 16840.3,
        "duration": 1018,
        "from_event_id": 110,
        "to_event_id": 112
      }
    ],
    "NPL96TGF": [
      {
        "addressFrom": "Zschepa, 04808 Lossatal",
        "addressTo": "Ortsmitte, 04451 Borsdorf",
        "arrivalFrom": 600,
        "arrivalTo": 720,
        "distance": 24669.3,
        "duration": 1632,
        "from_event_id": 114,
        "to_event_id": 106
      },
      {
        "addressFrom": "Ortsmitte, 04451 Borsdorf",
        "addressTo": "Ortsmitte, 04916 Herzberg (Elster)",
        "arrivalFrom": 720,
        "arrivalTo": 854,
        "distance": 73853.9,
        "duration": 4496,
        "from_event_id": 106,
        "to_event_id": 108
      },
      {
        "addressFrom": "Ortsmitte, 04916 Herzberg (Elster)",
        "addressTo": "Großrössen, 04895 Falkenberg/Elster",
        "arrivalFrom": 854,
        "arrivalTo": 960,
        "distance": 6754.6,
        "duration": 531,
        "from_event_id": 108,
        "to_event_id": 109
      },
      {
        "addressFrom": "Großrössen, 04895 Falkenberg/Elster",
        "addressTo": "Gräfendorf, 04916 Herzberg (Elster)",
        "arrivalFrom": 960,
        "arrivalTo": 1080,
        "distance": 2805,
        "duration": 272,
        "from_event_id": 109,
        "to_event_id": 113
      }
    ],
    "Y2GNPX2N": [
      {
        "addressFrom": "Ortsmitte, 04808 Thallwitz",
        "addressTo": "Ortsmitte, 04509 Wiedemar",
        "arrivalFrom": 600,
        "arrivalTo": 720,
        "distance": 44815.2,
        "duration": 2634,
        "from_event_id": 102,
        "to_event_id": 104
      },
      {
        "addressFrom": "Ortsmitte, 04509 Wiedemar",
        "addressTo": "Ortsmitte Nord, 04509 Wiedemar",
        "arrivalFrom": 720,
        "arrivalTo": 840,
        "distance": 1229.2,
        "duration": 118,
        "from_event_id": 104,
        "to_event_id": 105
      },
      {
        "addressFrom": "Ortsmitte Nord, 04509 Wiedemar",
        "addressTo": "Ortsmitte, 04683 Belgershain",
        "arrivalFrom": 840,
        "arrivalTo": 960,
        "distance": 53421.6,
        "duration": 2726,
        "from_event_id": 105,
        "to_event_id": 111
      }
    ]
  },
  "vehicles": 3
}
```
## Configuration

Environment variables, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `RATE_LIMIT` | `20 per minute;300 per day` | Planning requests (`POST /` and `POST /v2` together) per client IP. Empty turns it off. Over the limit: `429` with `Retry-After`. |
| `MAX_EVENTS` | `100` | Most events, and most vehicles in a vehicle list, per request. |
| `PROXY_COUNT` | `0` | Set to the number of reverse proxies in front (e.g. `1` behind Traefik/Coolify) so limits apply per visitor. Keep `0` without a proxy, or clients can fake their IP. |
| `RATE_LIMIT_STORAGE` | `memory://` | Where request counts live. In memory, each gunicorn worker counts on its own, so a client can get up to (workers × limit); use `redis://…` for exact counts. |
| `OSRM_URL` | `https://osrm.microprefix.com` | OSRM server for driving times and distances (the `table` service). |
| `WEB_CONCURRENCY` | `2` | Gunicorn worker processes. |

## Landing page

`GET /` serves an interactive demo (`static/index.html`): add stops by address search or by
clicking the map, plan them with `POST /v2`, and watch the routes draw and the vehicles drive
the day. A JSON switch shows the raw request (editable), the response and a cURL command.

- Maps: OpenFreeMap vector tiles (no key). Road shapes: the OSRM route service.
- Address search: the public Photon API, called from the browser — only for this page; the API
  itself never geocodes.
- Link options: `?view=json`, `?theme=dark` or `?theme=light`, `?plan=1` (plans the example on load).

## POST /v2

The newer endpoint. It plans the same way as `POST /` but returns each route as an ordered
list of stops, and lets you attach your own data to events. `POST /` stays unchanged.

Request:

```json
{
  "vehicles": 3,
  "events": [
    {
      "address": "Ortsmitte, 04827 Machern",
      "lat": 51.36,
      "lng": 12.64,
      "start": 600,
      "end": 660,
      "service": 60,
      "id": 101,
      "metadata": { "customer": "A" }
    }
  ]
}
```

- `vehicles` (optional): a number, as for `POST /`, or a list of the vehicles you have:

  ```json
  "vehicles": [
    { "depot": { "address": "...", "lat": 51.56, "lng": 13.01 }, "shiftStart": 420, "shiftEnd": 1080,
      "metadata": { "plate": "L-AB 123" } },
    { "metadata": { "plate": "L-CD 456" } }
  ]
  ```

  All fields are optional. A vehicle without its own `depot` uses the shared `depot` (or
  starts and ends at its first and last stop if there's none). `shiftStart` / `shiftEnd`
  (minutes since midnight) bound when it may leave and must be back. The planner uses as
  few of these vehicles as possible, then the ones that need the least driving; it never
  adds vehicles beyond the list. If they can't serve every stop, the `422` error lists the
  events left over in `details`.
- `depot` (optional): `{ "address": "...", "lat": 51.34, "lng": 12.38, "metadata": ... }`. Every
  vehicle starts there and returns there; the drives out and back count towards the plan.
- `events[].address`, `events[].lat` and `events[].lng` are required. The API doesn't look up
  addresses: send the coordinates from your own geocoder (Google Maps, Mapbox, etc.), as
  numbers in the same `lat` / `lng` form Google uses. The address is only returned as-is.
- `events[].start`, `end` and `service`: as for `POST /`; minutes may have decimals.
- `events[].id` and `events[].metadata` (optional): any JSON, returned unchanged with the stop.

Response:

```json
{
  "vehicles": 3,
  "routes": [
    {
      "stops": [
        { "index": 0, "id": 101, "metadata": { "customer": "A" },
          "address": "Ortsmitte, 04827 Machern", "lat": 51.36, "lng": 12.64,
          "arrival": 600, "departure": 660, "travelDuration": null, "travelDistance": null },
        { "index": 2, "address": "...", "lat": 51.22, "lng": 12.46,
          "arrival": 720, "departure": 780, "travelDuration": 2410, "travelDistance": 38210 }
      ],
      "totalDuration": 2410,
      "totalDistance": 38210
    }
  ]
}
```

- `index`: the stop's position in the request's `events`, to match stops without an `id`.
- `arrival` / `departure`: minutes since midnight.
- `travelDuration` (seconds) / `travelDistance` (meters): driving from the previous stop,
  or from the depot for the first stop (`null` without a depot). `totalDuration` and
  `totalDistance` add them up per route, including the drive back to the depot.
- With a vehicle list, each route has `vehicle`: its `index` in the list and its `metadata`.
- With a depot, each route also has `depot`: its `address`, `lat`, `lng` and `metadata`,
  `departure` (leaving just in time for the first stop), `return` (minutes since midnight),
  and `returnTravelDuration` / `returnTravelDistance` for the drive back.

Errors: `400` with `details` listing every invalid field, `422` if no plan serves every
stop or some events can't be reached from any depot (listed in `details`), `502` if the
routing service is unavailable.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
```

The tests use a recorded OSRM response (`tests/fixtures`), so they run offline.

## License

Copyright (C) 2023–2026 microprefix

Routeplaner is free software under the [GNU Affero General Public License v3.0](LICENSE):
you may use, change and self-host it. If you run a modified version as a network service,
you must offer its source code to that service's users under the same license.
