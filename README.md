```md
# CSV Interpolation & Visualisation Dashboard (Streamlit)

This project provides a Streamlit web app to:

- Upload a CSV file containing **Timestamp(ms), Voltage(V), Current(A)**
- Convert Unix milliseconds timestamps into readable format: **yyyy-mm-dd hh:mm:ss:ms**
- Compute **Power(W) = Voltage(V) × Current(A)**
- Interpolate Voltage/Current at a fixed **millisecond step**
- View data in a **paged table** (for lakhs/millions of rows)
- Download processed / interpolated CSV
- Visualise interpolated data using fast, interactive Plotly charts (pan/zoom/scroll)

---

## 1) Folder structure

Recommended:

```

project_folder/
│── app.py
│── requirements.txt
│── README.md

````

---

## 2) Requirements

Create `requirements.txt`:

```txt
streamlit>=1.25,<2.0
pandas>=1.3,<3.0
numpy>=1.20,<3.0
plotly>=5.10,<6.0
````

Install dependencies:

```bash
pip install -r requirements.txt
```

---

## 3) Run the app

Run on port **8108**:

```bash
python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8108
```

Open in browser:

* On the same PC:
  `http://localhost:8108`

* On another device in the same network (LAN):
  `http://<YOUR_PC_IP>:8108`

### Find your PC IP (Windows)

Open PowerShell:

```powershell
ipconfig
```

Look for IPv4 Address (example: `192.168.1.25`)
Then use: `http://192.168.1.25:8108`

---

## 4) CSV input format

Your CSV must contain:

* `Timestamp(ms)` → Unix time **in milliseconds** since 1970
* `Voltage(V)`
* `Current(A)`

Example:

```csv
Timestamp(ms),Voltage(V),Current(A)
1765810012345,87.13,2.45
1765810012545,87.20,2.44
```

### Column name variations supported

The app automatically recognizes common variations like:

* `timestampms`, `time(ms)`, `timestamp`
* `voltage`, `voltagev`, `Voltage (V)`
* `current`, `currenta`, `Current (A)`

---

## 5) What the app does

### Step A — Upload & clean the CSV

After upload, the app:

1. Detects required columns
2. Converts them to numeric
3. Sorts rows by timestamp
4. If duplicate timestamps exist, it averages them
5. Adds:

   * `Datetime` (pandas datetime)
   * `Timestamp` (string: yyyy-mm-dd hh:mm:ss:ms)
   * `Power(W)` = Voltage × Current

### Step B — Optional unit multipliers

If your data is scaled:

* Voltage is in **mV** → set Voltage multiplier = `0.001`
* Current is in **mA** → set Current multiplier = `0.001`

If values are already correct, keep multipliers at `1.0`.

### Step C — Interpolation (milliseconds)

You provide:

* Start time (yyyy-mm-dd hh:mm:ss:ms)
* End time (yyyy-mm-dd hh:mm:ss:ms)
* Step in ms (example: 200)

The app generates points every `step_ms`.
If a timestamp is missing in original data, it performs **linear interpolation** using the nearest samples.

### Step D — Max gap protection (important)

Large gaps can create misleading straight lines if interpolated.

To avoid this, you set **Max gap allowed for interpolation (ms)**:

* If the gap between two real samples is larger than this value, interpolation outputs **NaN** so plots show a break.

Recommended starting value:

* `60000 ms` (1 minute)

### Step E — Table paging + download

You can:

* View original or interpolated dataset
* Paginate through data (100–10,000 rows per page)
* Download selected dataset as CSV

---

## 6) Visualisation dashboard

After interpolation, click **Visualise**.

Features:

* Tabs: Time vs Voltage, Time vs Current, Time vs Power
* Fast Plotly WebGL rendering
* Interactive controls:

  * PAN (drag, including Y-axis)
  * Zoom (mouse wheel)
  * Reset/zoom box (Plotly toolbar)
  * Time scrollbar (Plotly range slider)
* Y-axis modes:

  * Min/Max + padding (recommended)
  * Robust (less sensitive to spikes)
  * Auto (Plotly decides)

### Time window selection modes

You can select plot range using:

* Day → choose an hour range inside that day
* Hour → choose minute range inside the hour
* Minute → choose second range inside the minute
* Second → choose millisecond range inside the second
* Millisecond → direct Start/End entry (yyyy-mm-dd hh:mm:ss:ms)

---

## 7) Tips for best plotting

* Use a smaller time window when plotting very large datasets
* Use max-points plotting limit to keep browser responsive
* Increase Y padding if lines appear close to the edge
* Use Max gap to prevent fake lines across missing data

---

## 8) Troubleshooting

### `streamlit` not found

Install dependencies:

```bash
pip install -r requirements.txt
```

### App opens but not reachable from another device

* Make sure you run with: `--server.address 0.0.0.0`
* Allow firewall access for Python/Streamlit
* Use correct LAN IP address

### Plot looks like it has long flat lines

Increase max-gap protection or select a smaller time window.

---

## 9) License

Internal / private usage (customize as needed).

```
```
