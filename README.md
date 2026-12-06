# CECS 327 Assignment 8

## Setup

Each teammate keeps a separate DataNiz account and PostgreSQL database. Share the relevant devices after both accounts have collected local readings. Record the sharing start time for each device in UTC or with an explicit time zone offset. Do not import the peer's historical records into the local database.

Install Python 3.10 or later on the client and server machines. On the server:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item config.example.json config.local.json
```

Set HOUSE_A_DATABASE_URL and HOUSE_B_DATABASE_URL privately in the server shell. Use read-only PostgreSQL credentials where possible. Never commit connection strings.

Run inspect_db.py for each database to confirm device IDs and sensor keys. Update config.local.json with all devices, the actual per-device share times and verified units. All six device UIDs and sensor keys in the example were verified against the live DataNiz data on Dec 1, 2026 (House A: Refrigerator 1, Refrigerator 2, Dishwasher; House B: SmartFridge1, SmartFridge2, SmartDishwasher). Share times: House A to House B 2026-11-30T23:38:31Z. House B shared its topic on 2026-12-02, but House A connected it on Dec 5, so House B's share times are the first readings that reached House A's database (2026-12-05T21:25:05Z to 21:25:14Z, per device). Forward-only replication starts when the receiver connects, not when the invite is sent. Set local_house to A or B in config.local.json depending on whose server is running. The default table is sensor_data_virtual. Change it only after checking the actual schema.

```powershell
.\.venv\Scripts\python inspect_db.py --house A
.\.venv\Scripts\python inspect_db.py --house B
.\.venv\Scripts\python server.py --host 0.0.0.0 --port 4916
```

On macOS or Linux, keep the connection strings in a .env file (gitignored), with each value in single quotes because Neon URLs contain &:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp config.example.json config.local.json   # then set "local_house"
set -a; . ./.env; set +a
.venv/bin/python inspect_db.py --house B
.venv/bin/python server.py --host 0.0.0.0 --port 4916
```

The local house's database is required at startup. If the peer database variable is missing or unreachable, the server starts with a warning, and peer history from before sharing is reported as incomplete instead of being guessed.

On the client machine, run python client.py --host SERVER_PRIVATE_IP --port 4916. Restrict TCP port 4916 to the client VM's address. The protocol is plain TCP, so use a private network rather than exposing it publicly. Copy one of the three displayed queries exactly.

The client and server retain Assignment 6's IPv4 and port prompts when run without connection arguments. The interactive client sends queries on one TCP connection until /quit. Each request and JSON response ends with a newline. The server now processes IoT queries instead of returning uppercase text.

## Distributed retrieval

The configuration maps each DataNiz device UID to its owner, sensor keys, units and replication start time. For a peer device, the server reads the original peer database for the portion before sharing. After sharing, it checks the local replica for missing readings. If coverage is insufficient, it queries the peer database for that interval too. Unshared devices always use their owner's database.

The server combines readings in memory by device and event timestamp, with the original database preferred if a replica overlaps a fallback. It does not copy records into either database. Sorted timestamps make the coverage and calculation passes linear after retrieval and sorting. Each response lists the database used for each interval, the device owner and sample count.

Coverage is estimated from the configured maximum sampling gap (180 s: DataNiz sends one reading per minute, so one missed reading plus clock jitter is tolerated), including the edges of the requested window. Coverage measures delivery, so it uses every received timestamp, including readings later rejected as invalid values; each source in the response reports samples (valid) and invalid_samples. It cannot prove that every reading was delivered. Missing history is marked incomplete, and an electricity winner is suppressed if either house has incomplete coverage.

## Calculations

The first question's ambiguous "past hours" is interpreted as one hour. A week is seven days and a month is 30 days. Unix event timestamps are converted to fixed PST (UTC-8) for display.

Moisture: convert fractions to percentages if needed, calculate each refrigerator's sample mean, then average the refrigerator means equally. The native moisture scale must be verified; do not claim it measures air humidity without evidence.

Water: convert flow to liters per minute and integrate consecutive readings using left-hand sample hold. A flow episode starts above the configured threshold after an observed off reading and ends at the next off reading. Episodes cut off by the query boundary or a sampling gap are excluded. Convert liters to US gallons using 3.785411784 L per gallon. A flow episode is only a proxy for a full dishwasher cycle until validated against device behavior. If no complete episode exists, return unavailable.

Electricity: estimate energy in kWh from current in amperes, assumed 120 V, assumed power factor 1 and the observed time intervals. The formula is sum(V * PF * I * seconds) / 3,600,000. The comparison covers the monitored appliances only. Current by itself cannot establish total household electricity or prove abnormal usage. Long gaps are excluded, and edge intervals without observations are not extrapolated.

Units are percent, A and L/min for both houses. The flow threshold is 1.0 L/min because House A's dishwasher flow never drops below 1.0, so a lower threshold would never see a cycle end. House A's ACS712 current sensors reported short runs of negative values (down to about -40 A) until the range was fixed on Dec 5 around 1:47 PM PST. Negative values are excluded from the energy sum and counted as invalid_samples; runs longer than the gap tolerance are not bridged, so House A's energy in windows that include those runs is slightly underestimated. Sensor precision and real sampling cadence still need to be recorded from both accounts.

## Local tests

```powershell
python -m unittest -v
python server.py --demo
# In a second terminal:
python client.py --host 127.0.0.1 --port 4916
```

Demo mode uses synthetic readings in two separate memory stores. It demonstrates query routing but is not evidence of live replication or actual household results. Live validation is required before submission.
