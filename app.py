"""
Streamlit CSV Interpolation + Visualisation Dashboard (Python 3.12 server-ready)

Install:
  python -m pip install --upgrade pip
  python -m pip install streamlit pandas numpy plotly

Run:
  python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8108

Plot navigation (Plotly):
- Mouse wheel: zoom (scrollZoom enabled)
- Drag on plot: PAN (dragmode="pan")
- Modebar (top-right): zoom box / reset, etc.

NOTE (Streamlit 2025):
- Replaced deprecated use_container_width with width="stretch"
- Added wrappers so it still runs on older Streamlit versions too.
"""

import io
import re
import hashlib
from datetime import datetime, date, time
from typing import Tuple, Optional, Dict

import numpy as np
import pandas as pd
import streamlit as st
import plotly.graph_objects as go


# =============================================================================
# 1) Page setup
# =============================================================================
st.set_page_config(page_title="CSV Interpolation (ms)", layout="wide")


def _rerun():
    """Streamlit renamed rerun API; support older/newer versions gracefully."""
    try:
        st.rerun()
    except AttributeError:
        st.experimental_rerun()


# =============================================================================
# 1.1) Width/Container compatibility wrappers (fixes 2025 warnings)
# =============================================================================
def st_dataframe_stretch(df, **kwargs):
    """
    Newer Streamlit: st.dataframe(..., width="stretch")
    Older Streamlit: st.dataframe(..., use_container_width=True)
    """
    try:
        return st.dataframe(df, width="stretch", **kwargs)
    except TypeError:
        return st.dataframe(df, use_container_width=True, **kwargs)


def st_plotly_chart_stretch(fig, **kwargs):
    """
    Newer Streamlit: st.plotly_chart(..., width="stretch")
    Older Streamlit: st.plotly_chart(..., use_container_width=True)
    """
    try:
        return st.plotly_chart(fig, width="stretch", **kwargs)
    except TypeError:
        return st.plotly_chart(fig, use_container_width=True, **kwargs)


# =============================================================================
# 2) Small helper: styled buttons
# =============================================================================
def sbutton(label: str, key: str, primary: bool = False, disabled: bool = False) -> bool:
    """
    Newer Streamlit supports st.button(..., type="primary").
    Older versions do not. We fall back safely.
    """
    try:
        return st.button(label, key=key, type=("primary" if primary else "secondary"), disabled=disabled)
    except TypeError:
        return st.button(label, key=key, disabled=disabled)


# =============================================================================
# 3) Help panel (expanded, step-by-step)
# =============================================================================
def render_help() -> None:
    with st.expander("Help / What do these options do? (step-by-step)", expanded=False):
        st.markdown(
            """
## A) Your CSV: required columns

Your CSV must contain **three columns** (names can vary slightly; the app auto-detects common variations):

- **Timestamp(ms)** : Unix epoch time in **milliseconds** since 1970  
- **Voltage(V)**
- **Current(A)**

Example row:
- Timestamp(ms) = `1765810000000`
- Voltage(V) = `87.13`
- Current(A) = `2.45`

---

## B) Main page: Upload → Interpolate → Download

### 1) Upload your CSV
- Use the uploader to select your `.csv`.
- The app will:
  - rename columns to standard names,
  - convert to numeric,
  - **sort by timestamp**,
  - average duplicates (same Timestamp repeated).

### 2) Multipliers (optional, for unit scaling)
Use this when your sensor stores values in smaller units:
- If voltage is stored in **mV**, set **Voltage multiplier = 0.001**
- If current is stored in **mA**, set **Current multiplier = 0.001**
If your data is already in V and A, leave both as **1.0**.

Why this exists:
- Many loggers store integers like 87130 (mV) instead of 87.130 (V).

### 3) Start time / End time
These define the window you want to interpolate **inside** your uploaded data.

Format required:
`yyyy-mm-dd hh:mm:ss:ms`  
Example:
`2025-12-14 17:36:34:729`

Rules:
- Start must be >= first sample time
- End must be <= last sample time
- End must be greater than Start

### 4) Interpolation step (ms)
This controls how frequently the output points are generated.

Example (step = 200 ms):  
The output will contain:
- ...:000
- ...:200
- ...:400
- ...:600
- ...:800
- next second ...:000

Smaller step:
- more points,
- smoother plots,
- **bigger output CSV** and more CPU.

### 5) Max gap allowed (ms) ✅ VERY IMPORTANT
This prevents fake straight lines across big missing regions.

If the gap between two real samples is bigger than **Max gap**:
- we output **NaN** for the interpolated points in that gap,
- Plotly will show a **break** (instead of a fake diagonal line).

Good starting value:
- **60,000 ms** (1 minute)

If your data is sampled every 200 ms, you can use something like:
- 2,000 ms or 5,000 ms (depending on expected short dropouts)

### 6) View table + pagination
- “View table” shows the dataset with paging.
- “Rows per page” changes how many rows you see at a time.
- “Page” jumps directly.

### 7) Download CSV
You can download either:
- Original cleaned dataset
- Interpolated dataset

Download includes:
- Timestamp(ms)
- Timestamp (human readable)
- Voltage(V)
- Current(A)
- Power(W)

---

## C) Visualisation page: how selection mode works

### 1) Plot dataset
- **Interpolated**: plot the interpolated points (most common)
- **Original**: plot only the original samples (raw points)
- **Both (Overlay)**: compare both on one graph  
  (Original = markers, Interpolated = line)

### 2) Select date
The app lists “Available dates” that exist in the data (based on Datetime).

You choose a single date, then define a window inside that day.

### 3) Selection mode (Day / Hour / Minute / Second / Millisecond)
This is just a **convenient way** to select a time window:

- **Day**
  - You pick an **hour range** inside the selected day  
  - Example: 10 → 12 means 10:00:00.000 to 12:59:59.999

- **Hour**
  - You pick one **hour**, then a **minute range** inside that hour  
  - Example: hour=17, minutes 10→20 means 17:10:00.000 to 17:20:59.999

- **Minute**
  - You pick hour + minute, then a **second range**  
  - Example: 17:36, seconds 10→15 means 17:36:10.000 to 17:36:15.999

- **Second**
  - You pick hour + minute + second, then a **millisecond range**  
  - Example: 17:36:34, ms 100→300 means 17:36:34.100 to 17:36:34.300

- **Millisecond**
  - You type exact Start/End in `yyyy-mm-dd hh:mm:ss:ms` format  
  - Use this for “exact cut” debugging.

If you choose a window where no points exist:
- you’ll see “No data points exist in this time window.”

---

## D) Plot options: what each setting means

### 1) Y scaling: Min/Max vs Robust vs Auto
This only affects how the Y-axis range is chosen.

- **Min/Max (recommended)**
  - Uses full min and max values in the selected window,
  - Adds **padding** so the line does not touch the edges,
  - Best for “do not cut values”.

- **Robust**
  - Uses the **1st to 99th percentile** instead of min/max,
  - Helps when there are extreme spikes that compress the rest of the plot,
  - Spikes might appear clipped (by design), because robust range ignores extremes.

- **Auto**
  - Plotly decides the y-range,
  - Sometimes it looks too tight or too loose depending on data.

### 2) Show markers
- ON: shows points (dots) on top of line
- OFF: shows only line (faster and cleaner for huge datasets)

### 3) Y padding (%)
When using Min/Max or Robust, padding expands the y-range:
- Higher padding gives extra headroom above/below the curve.
- If your plot *looks cut*, increase padding (e.g., 10% → 20%).

### 4) Max points to draw (plot only)
This is a **performance control**.
If your window has too many points, the browser can lag.

So the app will keep every Nth point for plotting:
- The saved CSV is still full-resolution,
- Only the *plot* is downsampled.

### 5) Use nice Y ticks
Chooses “nice” tick spacing (1/2/5 × 10^n style).
This makes the Y-axis easier to read.

### 6) Manual Y range (override)
Strongest control to avoid clipping.
If enabled:
- you set exact min/max for Y axis,
- the plot will use your range even if auto/min/max would choose differently.

---

## E) Plot navigation tips (Plotly)
- Mouse wheel = zoom
- Drag on plot = PAN (including up/down Y)
- X-axis range slider (under plot) = fast time scrolling
- Modebar (top-right) = zoom box, reset axes, save image
"""
        )


# =============================================================================
# 4) CSV parsing helpers
# =============================================================================
def _norm(s: str) -> str:
    """Normalize column names so we can match common variations."""
    return re.sub(r"\s+", "", str(s).strip().lower())


def coerce_columns(df: pd.DataFrame) -> pd.DataFrame:
    rename = {}
    for c in df.columns:
        n = _norm(c)
        if n in {"timestamp(ms)", "timestampms", "timestamp", "time(ms)", "timems"}:
            rename[c] = "Timestamp(ms)"
        elif n in {"voltage(v)", "voltagev", "voltage"}:
            rename[c] = "Voltage(V)"
        elif n in {"current(a)", "currenta", "current"}:
            rename[c] = "Current(A)"

    df = df.rename(columns=rename)

    need = {"Timestamp(ms)", "Voltage(V)", "Current(A)"}
    missing = need - set(df.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}. Found: {list(df.columns)}")

    df = df[["Timestamp(ms)", "Voltage(V)", "Current(A)"]].copy()

    df["Timestamp(ms)"] = pd.to_numeric(df["Timestamp(ms)"], errors="coerce")
    df["Voltage(V)"] = pd.to_numeric(df["Voltage(V)"], errors="coerce")
    df["Current(A)"] = pd.to_numeric(df["Current(A)"], errors="coerce")

    df = df.dropna(subset=["Timestamp(ms)", "Voltage(V)", "Current(A)"]).copy()
    df["Timestamp(ms)"] = df["Timestamp(ms)"].astype("int64")
    df = df.sort_values("Timestamp(ms)", ascending=True, kind="mergesort").reset_index(drop=True)
    df = df.groupby("Timestamp(ms)", as_index=False).mean(numeric_only=True)
    df = df.sort_values("Timestamp(ms)", ascending=True, kind="mergesort").reset_index(drop=True)
    return df


def apply_multipliers(df: pd.DataFrame, v_mul: float, c_mul: float) -> pd.DataFrame:
    df = df.copy()
    df["Voltage(V)"] = df["Voltage(V)"] * float(v_mul)
    df["Current(A)"] = df["Current(A)"] * float(c_mul)
    return df


# =============================================================================
# 5) Timestamp conversion helpers
# =============================================================================
def fmt_ms(ts_ms: int) -> str:
    t = pd.to_datetime(int(ts_ms), unit="ms")
    ms = int(ts_ms) % 1000
    return t.strftime("%Y-%m-%d %H:%M:%S") + f":{ms:03d}"


def parse_ms_timestr(s: str) -> int:
    s = s.strip()
    if s.count(":") < 3:
        raise ValueError("Format must be: yyyy-mm-dd hh:mm:ss:ms (example: 2025-12-14 17:36:34:729)")
    base, ms_str = s.rsplit(":", 1)
    ms = int(ms_str)
    if not (0 <= ms <= 999):
        raise ValueError("Milliseconds must be 0..999")
    dt = pd.to_datetime(base, format="%Y-%m-%d %H:%M:%S", errors="raise")
    return int(dt.value // 1_000_000) + ms


def add_time_and_power(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    ts = df["Timestamp(ms)"].astype("int64")
    dt = pd.to_datetime(ts, unit="ms")
    ms = (ts % 1000).astype("int64")
    df["Datetime"] = dt
    df["Timestamp"] = dt.dt.strftime("%Y-%m-%d %H:%M:%S") + ":" + ms.astype(str).str.zfill(3)
    df["Power(W)"] = (df["Voltage(V)"] * df["Current(A)"]).round(3)
    return df


# =============================================================================
# 6) Interpolation with "max gap" rule
# =============================================================================
def interpolate_ms_with_gap(
    df: pd.DataFrame,
    start_ms: int,
    end_ms: int,
    step_ms: int,
    max_gap_ms: int,
    cap_rows: int = 2_000_000
) -> pd.DataFrame:
    if step_ms <= 0:
        raise ValueError("Step must be > 0 ms")
    if max_gap_ms <= 0:
        raise ValueError("Max gap must be > 0 ms")
    if end_ms <= start_ms:
        raise ValueError("End must be greater than start")

    x = df["Timestamp(ms)"].to_numpy(dtype=np.int64)
    v = df["Voltage(V)"].to_numpy(dtype=float)
    c = df["Current(A)"].to_numpy(dtype=float)

    x_min, x_max = int(x[0]), int(x[-1])
    if start_ms < x_min or end_ms > x_max:
        raise ValueError(
            f"Start/End must be within data range:\n"
            f"  start >= {fmt_ms(x_min)}\n"
            f"  end   <= {fmt_ms(x_max)}"
        )

    n = int((end_ms - start_ms) // step_ms) + 1
    if n > cap_rows:
        raise ValueError(f"Too many rows: {n:,}. Increase step or reduce time window.")

    t = start_ms + np.arange(n, dtype=np.int64) * step_ms

    idx = np.searchsorted(x, t, side="left")
    right = idx
    left = idx - 1

    v_out = np.full(t.shape, np.nan, dtype=float)
    c_out = np.full(t.shape, np.nan, dtype=float)

    exact = (right < len(x)) & (x[right] == t)
    v_out[exact] = v[right[exact]]
    c_out[exact] = c[right[exact]]

    can = (~exact) & (left >= 0) & (right < len(x))
    if np.any(can):
        xl = x[left[can]]
        xr = x[right[can]]
        gap = xr - xl

        ok = gap <= max_gap_ms
        w = (t[can] - xl) / gap

        vv = v[left[can]] + w * (v[right[can]] - v[left[can]])
        cc = c[left[can]] + w * (c[right[can]] - c[left[can]])

        vv[~ok] = np.nan
        cc[~ok] = np.nan

        v_out[can] = vv
        c_out[can] = cc

    out = pd.DataFrame({
        "Timestamp(ms)": t,
        "Voltage(V)": np.round(v_out, 3),
        "Current(A)": np.round(c_out, 3),
    })
    return add_time_and_power(out)


# =============================================================================
# 7) Stats helpers
# =============================================================================
def dataset_stats(df: pd.DataFrame) -> Dict[str, float]:
    out: Dict[str, float] = {
        "ts_min": int(df["Timestamp(ms)"].min()),
        "ts_max": int(df["Timestamp(ms)"].max()),
    }

    for col, kmin, kmax in [
        ("Voltage(V)", "v_min", "v_max"),
        ("Current(A)", "c_min", "c_max"),
        ("Power(W)", "p_min", "p_max"),
    ]:
        arr = df[col].to_numpy(dtype=float)
        arr = arr[np.isfinite(arr)]
        if arr.size == 0:
            out[kmin], out[kmax] = float("nan"), float("nan")
        else:
            out[kmin], out[kmax] = float(arr.min()), float(arr.max())
    return out


def paginate(df: pd.DataFrame, page: int, page_size: int) -> pd.DataFrame:
    a = page * page_size
    b = a + page_size
    return df.iloc[a:b]


def df_to_csv_bytes(df: pd.DataFrame) -> bytes:
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8")


# =============================================================================
# 8) Plot helpers
# =============================================================================
def tickformatstops_default():
    return [
        dict(dtickrange=[None, 1000], value="%H:%M:%S.%L\n%Y-%m-%d"),
        dict(dtickrange=[1000, 60_000], value="%H:%M:%S\n%Y-%m-%d"),
        dict(dtickrange=[60_000, 3_600_000], value="%H:%M\n%Y-%m-%d"),
        dict(dtickrange=[3_600_000, 86_400_000], value="%H:%M\n%Y-%m-%d"),
        dict(dtickrange=[86_400_000, None], value="%Y-%m-%d"),
    ]


def compute_y_range(df: pd.DataFrame, y_col: str, mode: str, pad_pct: float) -> Optional[Tuple[float, float]]:
    if mode == "Auto":
        return None

    arr = df[y_col].to_numpy(dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return (0.0, 1.0)

    if mode == "Robust":
        lo = float(np.percentile(arr, 1))
        hi = float(np.percentile(arr, 99))
    else:
        lo = float(arr.min())
        hi = float(arr.max())

    if hi == lo:
        pad = abs(hi) * (pad_pct / 100.0) + 1.0
    else:
        pad = (hi - lo) * (pad_pct / 100.0)

    return (lo - pad, hi + pad)


def _nice_step(span: float, target_ticks: int = 8) -> float:
    if span <= 0:
        return 1.0
    raw = span / max(1, target_ticks)
    exp = np.floor(np.log10(raw))
    base = raw / (10 ** exp)
    if base <= 1:
        nice = 1
    elif base <= 2:
        nice = 2
    elif base <= 5:
        nice = 5
    else:
        nice = 10
    return float(nice * (10 ** exp))


def decimate(df: pd.DataFrame, max_points: int) -> Tuple[pd.DataFrame, int]:
    n = len(df)
    if max_points <= 0 or n <= max_points:
        return df, 1
    stride = int(np.ceil(n / max_points))
    return df.iloc[::stride].copy(), stride


def make_plot(
    df: pd.DataFrame,
    y_col: str,
    title: str,
    y_mode: str,
    show_markers: bool,
    y_pad_pct: float,
    manual_y: Optional[Tuple[float, float]] = None,
    nice_ticks: bool = True,
    y_tickformat: str = ".3f",
) -> go.Figure:
    mode = "lines+markers" if show_markers else "lines"
    hover = "<b>%{customdata}</b><br>" + f"{y_col}: %{{y:.3f}}<br>" + "<extra></extra>"

    if manual_y is not None:
        y_range = (float(manual_y[0]), float(manual_y[1]))
    else:
        y_range = compute_y_range(df, y_col, y_mode, y_pad_pct)

    fig = go.Figure()
    fig.add_trace(
        go.Scattergl(
            x=df["Datetime"],
            y=df[y_col],
            mode=mode,
            marker=dict(size=3),
            line=dict(width=2),
            customdata=df["Timestamp"],
            hovertemplate=hover,
            name=y_col,
        )
    )

    dtick = None
    if nice_ticks and y_range is not None:
        span = float(y_range[1] - y_range[0])
        dtick = _nice_step(span, target_ticks=8)

    fig.update_layout(
        template="plotly_dark",
        title=title,
        height=780,
        margin=dict(l=70, r=30, t=80, b=60),
        hovermode="x unified",
        dragmode="pan",
        xaxis=dict(
            title="Time",
            tickformatstops=tickformatstops_default(),
            showgrid=True,
            gridcolor="rgba(255,255,255,0.12)",
            rangeslider=dict(visible=True, thickness=0.10),
            automargin=True,
        ),
        yaxis=dict(
            title=y_col,
            showgrid=True,
            gridcolor="rgba(255,255,255,0.12)",
            zeroline=False,
            automargin=True,
            tickformat=y_tickformat,
            autorange=True if y_range is None else False,
        ),
    )

    if y_range is not None:
        fig.update_yaxes(range=[y_range[0], y_range[1]])

    if dtick is not None and dtick > 0:
        fig.update_yaxes(dtick=dtick)

    return fig


# =============================================================================
# 9) Session state
# =============================================================================
defaults = {
    "upload_sig": None,
    "raw_df": None,
    "interp_df": None,
    "page": 0,
    "ui_page": "main",
    "show_table": False,
    "v_mul": 1.0,
    "c_mul": 1.0,
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v


# =============================================================================
# 10) MAIN PAGE
# =============================================================================
def render_main():
    st.title("CSV Upload and Interpolation Dashboard")
    render_help()

    st.markdown("## 1) Upload your CSV")
    uploaded = st.file_uploader(
        "CSV must contain Timestamp(ms), Voltage(V), Current(A)",
        type=["csv"]
    )

    st.markdown("## 2) Optional: multipliers (fix unit scaling)")
    c1, c2 = st.columns(2)
    with c1:
        v_mul = st.number_input("Voltage multiplier (e.g. mV→V use 0.001)", key="v_mul", step=0.1)
    with c2:
        c_mul = st.number_input("Current multiplier (e.g. mA→A use 0.001)", key="c_mul", step=0.1)

    if uploaded is not None:
        file_bytes = uploaded.getvalue()
        sig_input = file_bytes + f"|v={v_mul:.6f}|c={c_mul:.6f}".encode("utf-8")
        sig = hashlib.md5(sig_input).hexdigest()

        if st.session_state.upload_sig != sig:
            try:
                df0 = pd.read_csv(io.BytesIO(file_bytes))
                df0 = coerce_columns(df0)
                df0 = apply_multipliers(df0, v_mul, c_mul)
                df0 = add_time_and_power(df0)

                st.session_state.raw_df = df0
                st.session_state.interp_df = None
                st.session_state.page = 0
                st.session_state.show_table = False
                st.session_state.upload_sig = sig

                s0 = dataset_stats(df0)
                st.success(f"CSV loaded successfully. Rows: {len(df0):,}")
                st.write(f"Time range: **{fmt_ms(int(s0['ts_min']))}** → **{fmt_ms(int(s0['ts_max']))}**")

                if s0["v_max"] > 2000:
                    st.warning(
                        f"Voltage max looks large ({s0['v_max']:.3f}). "
                        f"If your sensor stores mV, set Voltage multiplier = 0.001."
                    )
                if s0["c_max"] > 2000:
                    st.warning(
                        f"Current max looks large ({s0['c_max']:.3f}). "
                        f"If your sensor stores mA, set Current multiplier = 0.001."
                    )

            except Exception as e:
                st.error(f"Error reading the CSV file: {e}")

    df = st.session_state.raw_df
    if df is None:
        st.info("Upload a CSV to continue.")
        return

    st.markdown("## 3) Configure interpolation")
    s0 = dataset_stats(df)

    r1, r2 = st.columns(2)
    with r1:
        start_text = st.text_input("Start time (yyyy-mm-dd hh:mm:ss:ms)", value=fmt_ms(int(s0["ts_min"])))
    with r2:
        end_text = st.text_input("End time (yyyy-mm-dd hh:mm:ss:ms)", value=fmt_ms(int(s0["ts_max"])))

    r3, r4, r5 = st.columns([1, 1, 2])
    with r3:
        step_ms = st.number_input("Interpolation step (ms)", value=200, min_value=1, step=1)
    with r4:
        max_gap_ms = st.number_input("Max gap allowed (ms)", value=60_000, min_value=1, step=1000)
    with r5:
        run = sbutton("Run interpolation", key="run_interp", primary=True)

    if run:
        try:
            s_ms = parse_ms_timestr(start_text)
            e_ms = parse_ms_timestr(end_text)

            out = interpolate_ms_with_gap(
                df=df,
                start_ms=s_ms,
                end_ms=e_ms,
                step_ms=int(step_ms),
                max_gap_ms=int(max_gap_ms),
            )

            st.session_state.interp_df = out
            st.session_state.show_table = False
            st.success(f"Interpolation completed. Output rows: {len(out):,}")
        except Exception as e:
            st.error(f"Interpolation error: {e}")

    st.markdown("## 4) Dataset min/max (quick check)")
    choice = st.radio("Choose dataset", ["Original", "Interpolated"], horizontal=True)

    if choice == "Interpolated" and st.session_state.interp_df is None:
        st.warning("Interpolated dataset not available yet. Run interpolation first.")
        return

    show_df = df if choice == "Original" else st.session_state.interp_df
    ss = dataset_stats(show_df)

    cA, cB, cC, cD = st.columns(4)
    cA.metric("Voltage (min → max)", f"{ss['v_min']:.3f} → {ss['v_max']:.3f}")
    cB.metric("Current (min → max)", f"{ss['c_min']:.3f} → {ss['c_max']:.3f}")
    cC.metric("Power (min → max)", f"{ss['p_min']:.3f} → {ss['p_max']:.3f}")
    cD.metric("Rows", f"{len(show_df):,}")

    st.write(f"Timestamp(ms): **{int(ss['ts_min'])} → {int(ss['ts_max'])}**")
    st.write(f"Time range: **{fmt_ms(int(ss['ts_min']))}** → **{fmt_ms(int(ss['ts_max']))}**")

    st.markdown("## 5) View table + download")
    if sbutton("View table", key="toggle_table", primary=True):
        st.session_state.show_table = not st.session_state.show_table

    if st.session_state.show_table:
        total = len(show_df)
        page_size = st.selectbox("Rows per page", [100, 500, 1000, 5000, 10000], index=2)
        max_page = max(0, (total - 1) // page_size)

        b1, b2, b3, b4 = st.columns([0.8, 0.8, 1.2, 2.2])
        with b1:
            if sbutton("Previous", key="prev"):
                st.session_state.page = max(0, st.session_state.page - 1)
        with b2:
            if sbutton("Next", key="next"):
                st.session_state.page = min(max_page, st.session_state.page + 1)
        with b3:
            st.session_state.page = st.number_input("Page", 0, max_page, int(st.session_state.page), 1)
        with b4:
            st.write(f"Total rows: **{total:,}** | Pages: **{max_page + 1}**")

        page_df = paginate(show_df, int(st.session_state.page), int(page_size))
        cols = ["Timestamp", "Timestamp(ms)", "Voltage(V)", "Current(A)", "Power(W)"]
        st_dataframe_stretch(page_df[[c for c in cols if c in page_df.columns]], height=520)

    filename = "original.csv" if choice == "Original" else "interpolated.csv"
    download_cols = ["Timestamp(ms)", "Timestamp", "Voltage(V)", "Current(A)", "Power(W)"]
    st.download_button(
        "Download selected dataset as CSV",
        data=df_to_csv_bytes(show_df[[c for c in download_cols if c in show_df.columns]]),
        file_name=filename,
        mime="text/csv",
    )

    st.markdown("## 6) Visualisation dashboard")
    if sbutton(
        "Open visualisation dashboard",
        key="go_vis",
        primary=True,
        disabled=(st.session_state.interp_df is None)
    ):
        st.session_state.ui_page = "visualise"
        _rerun()


# =============================================================================
# 11) VISUALISE PAGE
# =============================================================================
def render_visualise():
    st.title("Visualisation Dashboard")
    render_help()

    if sbutton("Back", key="back"):
        st.session_state.ui_page = "main"
        _rerun()

    raw = st.session_state.raw_df
    interp = st.session_state.interp_df

    if raw is None:
        st.warning("No CSV loaded.")
        return

    if interp is None or len(interp) == 0:
        st.warning("No interpolated dataset available. Go back and run interpolation first.")
        return

    if "Datetime" not in raw.columns or "Timestamp" not in raw.columns:
        raw = add_time_and_power(raw)
    if "Datetime" not in interp.columns or "Timestamp" not in interp.columns:
        interp = add_time_and_power(interp)

    st.markdown("## 1) Choose what to plot")
    plot_source = st.selectbox("Plot dataset", ["Interpolated", "Original", "Both (Overlay)"], index=0)

    st.markdown("## 2) Select the plotting time window")
    mode = st.selectbox("Selection mode", ["Day", "Hour", "Minute", "Second", "Millisecond"], index=0)

    all_dates = sorted(interp["Datetime"].dt.date.unique())
    st.write("Available dates:", ", ".join([d.strftime("%Y-%m-%d") for d in all_dates]))
    sel_date = st.selectbox("Select date", all_dates, format_func=lambda d: d.strftime("%Y-%m-%d"))

    def dt_for(sel_d: date, hh: int, mm: int, ss: int, ms: int) -> datetime:
        return datetime.combine(sel_d, time(hh, mm, ss, ms * 1000))

    if mode == "Day":
        h0, h1 = st.slider("Hour range", 0, 23, (0, 23), step=1)
        start_dt = dt_for(sel_date, h0, 0, 0, 0)
        end_dt = dt_for(sel_date, h1, 59, 59, 999)

    elif mode == "Hour":
        hour = st.selectbox("Hour", list(range(24)))
        m0, m1 = st.slider("Minute range", 0, 59, (0, 59), step=1)
        start_dt = dt_for(sel_date, hour, m0, 0, 0)
        end_dt = dt_for(sel_date, hour, m1, 59, 999)

    elif mode == "Minute":
        hour = st.selectbox("Hour", list(range(24)))
        minute = st.selectbox("Minute", list(range(60)))
        s0, s1 = st.slider("Second range", 0, 59, (0, 59), step=1)
        start_dt = dt_for(sel_date, hour, minute, s0, 0)
        end_dt = dt_for(sel_date, hour, minute, s1, 999)

    elif mode == "Second":
        hour = st.selectbox("Hour", list(range(24)))
        minute = st.selectbox("Minute", list(range(60)))
        second = st.selectbox("Second", list(range(60)))
        ms0, ms1 = st.slider("Millisecond range", 0, 999, (0, 999), step=1)
        start_dt = dt_for(sel_date, hour, minute, second, ms0)
        end_dt = dt_for(sel_date, hour, minute, second, ms1)

    else:
        default_start = datetime.combine(sel_date, time(0, 0, 0, 0)).strftime("%Y-%m-%d %H:%M:%S") + ":000"
        default_end = datetime.combine(sel_date, time(23, 59, 59, 999000)).strftime("%Y-%m-%d %H:%M:%S") + ":999"
        start_text = st.text_input("Start time", value=default_start)
        end_text = st.text_input("End time", value=default_end)

        try:
            s_ms = parse_ms_timestr(start_text)
            e_ms = parse_ms_timestr(end_text)
            start_dt = pd.to_datetime(s_ms, unit="ms").to_pydatetime()
            end_dt = pd.to_datetime(e_ms, unit="ms").to_pydatetime()
            if start_dt.date() != sel_date or end_dt.date() != sel_date:
                st.error("Start/End must be within the selected date.")
                return
            if end_dt <= start_dt:
                st.error("End must be greater than start.")
                return
        except Exception as e:
            st.error(f"Invalid Start/End: {e}")
            return

    st.caption(f"Selected window: {start_dt}  →  {end_dt}")

    def window_df(df_in: pd.DataFrame) -> pd.DataFrame:
        mask = (df_in["Datetime"] >= pd.Timestamp(start_dt)) & (df_in["Datetime"] <= pd.Timestamp(end_dt))
        return df_in.loc[mask].copy()

    raw_win = window_df(raw)
    int_win = window_df(interp)

    if plot_source == "Original" and raw_win.empty:
        st.warning("No original points in this time window.")
        return
    if plot_source == "Interpolated" and int_win.empty:
        st.warning("No interpolated points in this time window.")
        return
    if plot_source == "Both (Overlay)" and raw_win.empty and int_win.empty:
        st.warning("No points in this time window.")
        return

    st.markdown("## 3) Plot options (looks + performance)")
    p1, p2, p3, p4 = st.columns([1, 1, 1, 2])
    with p1:
        y_mode = st.selectbox("Y scaling", ["Min/Max", "Robust", "Auto"], index=0)
    with p2:
        show_markers = st.checkbox("Show markers", value=True)
    with p3:
        y_pad_pct = st.slider("Y padding (%)", 0, 80, 15, 1)
    with p4:
        max_points = st.number_input("Max points to draw (plot only)", value=200000, min_value=5000, step=5000)

    nice_ticks = st.checkbox("Use nice Y ticks (based on min/max)", value=True)
    use_manual_y = st.checkbox("Manual Y range (override)", value=False)

    def choose_plot_df() -> Tuple[pd.DataFrame, int]:
        if plot_source == "Original":
            return decimate(raw_win, int(max_points))
        if plot_source == "Interpolated":
            return decimate(int_win, int(max_points))
        d1, s1 = decimate(raw_win, max(5000, int(max_points // 2)))
        d2, s2 = decimate(int_win, max(5000, int(max_points // 2)))
        return (d2, max(s1, s2))

    df_plot, stride = choose_plot_df()
    if stride > 1:
        st.info(f"Plot downsampled for performance (stride ~ {stride}).")

    tabs = st.tabs(["Time vs Voltage", "Time vs Current", "Time vs Power"])

    def manual_y_slider_for(df_in: pd.DataFrame, col_name: str) -> Optional[Tuple[float, float]]:
        if not use_manual_y:
            return None
        arr = df_in[col_name].to_numpy(dtype=float)
        arr = arr[np.isfinite(arr)]
        if arr.size == 0:
            return None
        lo = float(arr.min())
        hi = float(arr.max())
        if lo == hi:
            lo -= 1.0
            hi += 1.0
        return st.slider(f"Manual Y range for {col_name}", min_value=lo, max_value=hi, value=(lo, hi))

    def overlay_plot(base_fig: go.Figure, col_name: str):
        if plot_source != "Both (Overlay)":
            return base_fig
        raw_d, _ = decimate(raw_win, max(5000, int(max_points // 2)))
        int_d, _ = decimate(int_win, max(5000, int(max_points // 2)))

        base_fig.add_trace(
            go.Scattergl(
                x=raw_d["Datetime"],
                y=raw_d[col_name],
                mode="markers",
                marker=dict(size=4),
                customdata=raw_d["Timestamp"],
                hovertemplate="<b>%{customdata}</b><br>" + f"{col_name}: %{{y:.3f}}<br><extra>Original</extra>",
                name="Original",
            )
        )
        base_fig.add_trace(
            go.Scattergl(
                x=int_d["Datetime"],
                y=int_d[col_name],
                mode="lines",
                line=dict(width=2),
                customdata=int_d["Timestamp"],
                hovertemplate="<b>%{customdata}</b><br>" + f"{col_name}: %{{y:.3f}}<br><extra>Interpolated</extra>",
                name="Interpolated",
            )
        )
        return base_fig

    with tabs[0]:
        man = manual_y_slider_for(df_plot, "Voltage(V)")
        fig = make_plot(
            df_plot, "Voltage(V)", "Time vs Voltage",
            y_mode=y_mode, show_markers=show_markers, y_pad_pct=y_pad_pct,
            manual_y=man, nice_ticks=nice_ticks, y_tickformat=".3f"
        )
        st_plotly_chart_stretch(overlay_plot(fig, "Voltage(V)"), config={"displayModeBar": True, "scrollZoom": True})

    with tabs[1]:
        man = manual_y_slider_for(df_plot, "Current(A)")
        fig = make_plot(
            df_plot, "Current(A)", "Time vs Current",
            y_mode=y_mode, show_markers=show_markers, y_pad_pct=y_pad_pct,
            manual_y=man, nice_ticks=nice_ticks, y_tickformat=".3f"
        )
        st_plotly_chart_stretch(overlay_plot(fig, "Current(A)"), config={"displayModeBar": True, "scrollZoom": True})

    with tabs[2]:
        man = manual_y_slider_for(df_plot, "Power(W)")
        fig = make_plot(
            df_plot, "Power(W)", "Time vs Power",
            y_mode=y_mode, show_markers=show_markers, y_pad_pct=y_pad_pct,
            manual_y=man, nice_ticks=nice_ticks, y_tickformat=".3f"
        )
        st_plotly_chart_stretch(overlay_plot(fig, "Power(W)"), config={"displayModeBar": True, "scrollZoom": True})


# =============================================================================
# 12) Router
# =============================================================================
if st.session_state.ui_page == "visualise":
    render_visualise()
else:
    render_main()
