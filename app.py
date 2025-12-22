"""
Streamlit CSV Interpolation + Visualisation Dashboard (Python 3.8 compatible)

Run:
  pip install streamlit pandas numpy plotly
  python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8108

How to pan/zoom in plots:
- Mouse wheel: zoom (enabled)
- Drag on plot: PAN (enabled by default)
- Use Plotly modebar icons (top-right) for zoom box / reset.
"""

import io
import re
import hashlib
from datetime import datetime, date, time
from typing import Tuple, Optional

import numpy as np
import pandas as pd
import streamlit as st
import plotly.graph_objects as go


# =============================================================================
# 1) Streamlit page setup
# =============================================================================
st.set_page_config(page_title="CSV Interpolation (ms)", layout="wide")


# =============================================================================
# 2) Small helper: styled buttons
#    (Newer Streamlit supports button type="primary"; older does not.)
# =============================================================================
def sbutton(label: str, key: str, primary: bool = False, disabled: bool = False) -> bool:
    try:
        return st.button(label, key=key, type=("primary" if primary else "secondary"), disabled=disabled)
    except TypeError:
        return st.button(label, key=key, disabled=disabled)


# =============================================================================
# 3) Help panel (teacher-style explanations)
# =============================================================================
def render_help() -> None:
    with st.expander("Help / What do these options do? (with examples)", expanded=False):
        st.markdown(
            """
### Required CSV columns
Your CSV must contain:
- **Timestamp(ms)** : Unix epoch time in **milliseconds** since 1970  
- **Voltage(V)**  
- **Current(A)**  

Example row:
- Timestamp(ms) = `1765810000000`
- Voltage(V) = `87.13`
- Current(A) = `2.45`

---

### Multipliers (when your values are scaled)
Sometimes sensors store values in smaller units:
- If voltage is in **mV**, set **Voltage multiplier = 0.001**
- If current is in **mA**, set **Current multiplier = 0.001**
If values are already correct, keep multipliers as **1.0**.

---

### Interpolation step (ms)
If step is 200 ms, output will contain a point every 200 milliseconds:
- 17:00:00:000
- 17:00:00:200
- 17:00:00:400
...

Smaller step => more points => bigger file.

---

### Max gap allowed for interpolation (ms)  ✅ IMPORTANT
If your real data has a big time gap (example: overnight),
linear interpolation creates a fake straight line across the gap.

So we add:
**Max gap allowed**.
If the gap between two real samples is larger than this value,
we output **NaN** (so plots show a break, not a fake line).

Recommended:
- Start with **60,000 ms (1 minute)**

---

### Plot controls: Y-axis cutting / scaling
If Y values look “cut”, that usually means the plot range is too tight.

In this app:
- Default Y scaling is **Min/Max + padding**, so it does **not cut values**.
- You can increase padding.
- You can also manually set Y range.
- Plot drag mode is PAN, so you can pan/drag in Y direction.

---

### Plot navigation
- **Mouse wheel** zooms in/out
- **Drag on plot** pans (including up/down Y-axis)
- Use the top-right Plotly icons to zoom-box or reset.
"""
        )


# =============================================================================
# 4) CSV parsing helpers
# =============================================================================
def _norm(s: str) -> str:
    """Normalize column names (remove spaces, lowercase) so we can match variations."""
    return re.sub(r"\s+", "", str(s).strip().lower())


def coerce_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Accept common column-name variations and rename to exactly:
      Timestamp(ms), Voltage(V), Current(A)
    """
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

    required = {"Timestamp(ms)", "Voltage(V)", "Current(A)"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}. Found: {list(df.columns)}")

    # Keep only the required columns in the desired order
    df = df[["Timestamp(ms)", "Voltage(V)", "Current(A)"]].copy()

    # Convert to numeric; drop invalid rows
    df["Timestamp(ms)"] = pd.to_numeric(df["Timestamp(ms)"], errors="coerce")
    df["Voltage(V)"] = pd.to_numeric(df["Voltage(V)"], errors="coerce")
    df["Current(A)"] = pd.to_numeric(df["Current(A)"], errors="coerce")
    df = df.dropna(subset=["Timestamp(ms)", "Voltage(V)", "Current(A)"]).copy()

    # Sort by time
    df["Timestamp(ms)"] = df["Timestamp(ms)"].astype("int64")
    df = df.sort_values("Timestamp(ms)")

    # If duplicates exist for same timestamp, average them
    df = df.groupby("Timestamp(ms)", as_index=False).mean(numeric_only=True)
    return df


def apply_multipliers(df: pd.DataFrame, v_mul: float, c_mul: float) -> pd.DataFrame:
    """Scale Voltage and Current if your CSV units are not directly in V/A."""
    df = df.copy()
    df["Voltage(V)"] = df["Voltage(V)"] * float(v_mul)
    df["Current(A)"] = df["Current(A)"] * float(c_mul)
    return df


# =============================================================================
# 5) Timestamp conversion helpers
# =============================================================================
def fmt_ms(ts_ms: int) -> str:
    """Unix milliseconds -> yyyy-mm-dd hh:mm:ss:ms"""
    t = pd.to_datetime(int(ts_ms), unit="ms")
    ms = int(ts_ms) % 1000
    return t.strftime("%Y-%m-%d %H:%M:%S") + f":{ms:03d}"


def parse_ms_timestr(s: str) -> int:
    """
    Parse yyyy-mm-dd hh:mm:ss:ms -> unix milliseconds
    Example: 2025-12-14 17:36:34:729
    """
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
    """
    Add convenient columns:
      - Datetime: pandas datetime from Timestamp(ms)
      - Timestamp: yyyy-mm-dd hh:mm:ss:ms string (for tooltips)
      - Power(W) = Voltage * Current
    """
    df = df.copy()
    ts = df["Timestamp(ms)"].astype("int64")
    dt = pd.to_datetime(ts, unit="ms")
    ms = (ts % 1000).astype("int64")

    df["Datetime"] = dt
    df["Timestamp"] = dt.dt.strftime("%Y-%m-%d %H:%M:%S") + ":" + ms.astype(str).str.zfill(3)
    df["Power(W)"] = (df["Voltage(V)"] * df["Current(A)"]).round(3)
    return df


# =============================================================================
# 6) Interpolation with a "max gap" rule (prevents fake long straight lines)
# =============================================================================
def interpolate_ms_with_gap(
    df: pd.DataFrame,
    start_ms: int,
    end_ms: int,
    step_ms: int,
    max_gap_ms: int,
    cap_rows: int = 2_000_000
) -> pd.DataFrame:
    """
    Create timestamps every step_ms.
    For each timestamp:
      - If it matches a real sample: use real value
      - Else linearly interpolate between nearest neighbors ONLY if
        (neighbor_gap <= max_gap_ms)
      - Otherwise output NaN so plots show a break (not a fake straight line)
    """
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
        raise ValueError(f"Start/End must be within data range: {x_min} .. {x_max} ms")

    n = int((end_ms - start_ms) // step_ms) + 1
    if n > cap_rows:
        raise ValueError(f"Too many rows: {n:,}. Increase step or reduce time window.")

    # Target timestamps
    t = start_ms + np.arange(n, dtype=np.int64) * step_ms

    # For each t, find insertion position in x
    idx = np.searchsorted(x, t, side="left")
    right = idx
    left = idx - 1

    v_out = np.full(t.shape, np.nan, dtype=float)
    c_out = np.full(t.shape, np.nan, dtype=float)

    # Exact matches (if t exists in x)
    exact = (right < len(x)) & (x[right] == t)
    v_out[exact] = v[right[exact]]
    c_out[exact] = c[right[exact]]

    # Interpolate where we have valid neighbors
    can = (~exact) & (left >= 0) & (right < len(x))
    if np.any(can):
        xl = x[left[can]]
        xr = x[right[can]]
        gap = xr - xl

        # Only interpolate if the neighbor gap is not too large
        ok = gap <= max_gap_ms

        # Linear interpolation weight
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
    out = add_time_and_power(out)
    return out


# =============================================================================
# 7) Stats + pagination helpers
# =============================================================================
def dataset_stats(df: pd.DataFrame) -> dict:
    """Compute min/max time and min/max voltage/current/power ignoring NaNs."""
    out = {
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
# 8) Plot helpers (fix axis labels + support pan on Y)
# =============================================================================
def tickformatstops_default():
    """
    Plotly will change label format automatically depending on zoom level.
    This reduces “axis labels disappearing” problems during zoom.
    """
    return [
        dict(dtickrange=[None, 1000], value="%H:%M:%S.%L\n%Y-%m-%d"),
        dict(dtickrange=[1000, 60_000], value="%H:%M:%S\n%Y-%m-%d"),
        dict(dtickrange=[60_000, 3_600_000], value="%H:%M\n%Y-%m-%d"),
        dict(dtickrange=[3_600_000, 86_400_000], value="%H:%M\n%Y-%m-%d"),
        dict(dtickrange=[86_400_000, None], value="%Y-%m-%d"),
    ]


def compute_y_range(df: pd.DataFrame, y_col: str, mode: str, pad_pct: float) -> Optional[Tuple[float, float]]:
    """
    Choose y-axis range:
    - Auto    : Plotly decides (no clipping, but may add extra space)
    - Min/Max : full min/max + padding (recommended to avoid cutting)
    - Robust  : 1..99 percentile + padding (reduces spike domination)
    """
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

    # Expand the range so values do not get cut at the top/bottom.
    return (lo - pad, hi + pad)


def decimate(df: pd.DataFrame, max_points: int) -> Tuple[pd.DataFrame, int]:
    """
    If too many points, keep every Nth point so the browser stays smooth.
    This does NOT change the actual saved data, only what is plotted.
    """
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
    manual_y: Optional[Tuple[float, float]] = None
) -> go.Figure:
    """
    Create a big interactive plot:
    - WebGL scatter for performance
    - Range slider for time scrolling
    - dragmode="pan" so you can pan in Y (and X)
    - y-range is Min/Max + padding by default (so values do not get cut)
    """
    mode = "lines+markers" if show_markers else "lines"

    # IMPORTANT: Use %{y} not {y} because Plotly does the substitution, not Python.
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

    fig.update_layout(
        template="plotly_dark",
        title=title,
        height=760,
        margin=dict(l=40, r=40, t=70, b=40),
        hovermode="x unified",

        # ✅ Drag pans the plot (including Y axis)
        dragmode="pan",

        xaxis=dict(
            title="Time",
            tickformatstops=tickformatstops_default(),
            showgrid=True,
            gridcolor="rgba(255,255,255,0.12)",
            rangeslider=dict(visible=True, thickness=0.10),  # time scrollbar
        ),
        yaxis=dict(
            title=y_col,
            showgrid=True,
            gridcolor="rgba(255,255,255,0.12)",
            zeroline=False,
            autorange=True if y_range is None else False,
        ),
    )

    if y_range is not None:
        fig.update_yaxes(range=[y_range[0], y_range[1]])

    return fig


# =============================================================================
# 9) Session state (keeps things from disappearing)
# =============================================================================
if "upload_sig" not in st.session_state:
    st.session_state.upload_sig = None
if "raw_df" not in st.session_state:
    st.session_state.raw_df = None
if "interp_df" not in st.session_state:
    st.session_state.interp_df = None
if "page" not in st.session_state:
    st.session_state.page = 0
if "ui_page" not in st.session_state:
    st.session_state.ui_page = "main"
if "show_table" not in st.session_state:
    st.session_state.show_table = False


# =============================================================================
# 10) MAIN PAGE: Upload → Interpolate → Table → Download
# =============================================================================
def render_main():
    st.title("CSV Upload and Interpolation Dashboard")

    render_help()

    st.markdown("## 1) Upload your CSV file")
    uploaded = st.file_uploader(
        "Upload a CSV containing Timestamp(ms), Voltage(V), Current(A)",
        type=["csv"]
    )

    st.markdown("## 2) (Optional) Correct units using multipliers")
    c1, c2 = st.columns(2)
    with c1:
        v_mul = st.number_input("Voltage multiplier", value=1.0, step=0.1)
    with c2:
        c_mul = st.number_input("Current multiplier", value=1.0, step=0.1)

    # Load CSV only when file OR multipliers change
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
                st.success(f"CSV loaded successfully. Total rows: {len(df0):,}")
                st.write(f"Time range: **{fmt_ms(s0['ts_min'])}** → **{fmt_ms(s0['ts_max'])}**")
            except Exception as e:
                st.error(f"Error reading the CSV file: {e}")

    df = st.session_state.raw_df
    if df is None:
        st.info("Please upload a CSV file to continue.")
        return

    st.markdown("## 3) Configure interpolation")
    s0 = dataset_stats(df)

    r1, r2 = st.columns(2)
    with r1:
        start_text = st.text_input("Start time (yyyy-mm-dd hh:mm:ss:ms)", value=fmt_ms(s0["ts_min"]))
    with r2:
        end_text = st.text_input("End time (yyyy-mm-dd hh:mm:ss:ms)", value=fmt_ms(s0["ts_max"]))

    r3, r4, r5 = st.columns([1, 1, 2])
    with r3:
        step_ms = st.number_input("Interpolation step (ms)", value=200, min_value=1, step=1)
    with r4:
        max_gap_ms = st.number_input("Max gap allowed for interpolation (ms)", value=60_000, min_value=1, step=1000)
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

    st.markdown("## 4) Inspect dataset statistics")
    choice = st.radio("Which dataset do you want to inspect?", ["Original", "Interpolated"], horizontal=True)

    if choice == "Interpolated" and st.session_state.interp_df is None:
        st.warning("Interpolated dataset does not exist yet. Run interpolation first.")
        return

    show_df = df if choice == "Original" else st.session_state.interp_df
    ss = dataset_stats(show_df)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Max Voltage (V)", f"{ss['v_max']:.3f}")
    m2.metric("Max Current (A)", f"{ss['c_max']:.3f}")
    m3.metric("Max Power (W)", f"{ss['p_max']:.3f}")
    m4.metric("Rows", f"{len(show_df):,}")

    st.write(f"Time range: **{fmt_ms(ss['ts_min'])}** → **{fmt_ms(ss['ts_max'])}**")
    st.write(f"Voltage(V): {ss['v_min']:.3f} → {ss['v_max']:.3f}")
    st.write(f"Current(A): {ss['c_min']:.3f} → {ss['c_max']:.3f}")
    st.write(f"Power(W):   {ss['p_min']:.3f} → {ss['p_max']:.3f}")

    st.markdown("## 5) Table and download")
    if sbutton("View / Hide table", key="toggle_table", primary=True):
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
        st.dataframe(page_df[[c for c in cols if c in page_df.columns]], use_container_width=True, height=520)

    filename = "original.csv" if choice == "Original" else "interpolated.csv"
    download_cols = ["Timestamp(ms)", "Timestamp", "Voltage(V)", "Current(A)", "Power(W)"]
    st.download_button(
        "Download the selected dataset as CSV",
        data=df_to_csv_bytes(show_df[[c for c in download_cols if c in show_df.columns]]),
        file_name=filename,
        mime="text/csv",
    )

    st.markdown("## 6) Visualisation dashboard")
    if sbutton("Open visualisation dashboard", key="go_vis", primary=True, disabled=(st.session_state.interp_df is None)):
        st.session_state.ui_page = "visualise"
        st.rerun()


# =============================================================================
# 11) VISUALISE PAGE
# =============================================================================
def render_visualise():
    st.title("Visualisation Dashboard (Interpolated Data)")

    render_help()

    if sbutton("Back to upload / interpolation", key="back"):
        st.session_state.ui_page = "main"
        st.rerun()

    interp = st.session_state.interp_df
    if interp is None or len(interp) == 0:
        st.warning("No interpolated dataset is available. Please run interpolation first.")
        return

    # Make sure time columns exist
    if "Datetime" not in interp.columns or "Timestamp" not in interp.columns:
        interp = add_time_and_power(interp)

    # -----------------------------
    # A) Choose selection mode
    # -----------------------------
    st.markdown("## 1) Select the plotting time window")

    mode = st.selectbox("Selection mode", ["Day", "Hour", "Minute", "Second", "Millisecond"], index=0)

    # Get all available dates
    all_dates = sorted(interp["Datetime"].dt.date.unique())
    st.write("Available dates:", ", ".join([d.strftime("%Y-%m-%d") for d in all_dates]))
    sel_date = st.selectbox("Select date", all_dates, format_func=lambda d: d.strftime("%Y-%m-%d"))

    # Helper: build datetime with ms
    def dt_for(sel_d: date, hh: int, mm: int, ss: int, ms: int) -> datetime:
        return datetime.combine(sel_d, time(hh, mm, ss, ms * 1000))

    # -----------------------------
    # B) Build start_dt / end_dt based on mode
    # -----------------------------
    if mode == "Day":
        st.write("Choose an hour range inside the selected day.")
        h0, h1 = st.slider("Hour range", 0, 23, (0, 23), step=1)
        start_dt = dt_for(sel_date, h0, 0, 0, 0)
        end_dt = dt_for(sel_date, h1, 59, 59, 999)

    elif mode == "Hour":
        st.write("Choose an hour, then choose a minute range inside that hour.")
        hour = st.selectbox("Hour", list(range(24)))
        m0, m1 = st.slider("Minute range", 0, 59, (0, 59), step=1)
        start_dt = dt_for(sel_date, hour, m0, 0, 0)
        end_dt = dt_for(sel_date, hour, m1, 59, 999)

    elif mode == "Minute":
        st.write("Choose hour and minute, then choose a second range inside that minute.")
        hour = st.selectbox("Hour", list(range(24)))
        minute = st.selectbox("Minute", list(range(60)))
        s0, s1 = st.slider("Second range", 0, 59, (0, 59), step=1)
        start_dt = dt_for(sel_date, hour, minute, s0, 0)
        end_dt = dt_for(sel_date, hour, minute, s1, 999)

    elif mode == "Second":
        st.write("Choose hour, minute, second, then choose a millisecond range inside that second.")
        hour = st.selectbox("Hour", list(range(24)))
        minute = st.selectbox("Minute", list(range(60)))
        second = st.selectbox("Second", list(range(60)))
        ms0, ms1 = st.slider("Millisecond range", 0, 999, (0, 999), step=1)
        start_dt = dt_for(sel_date, hour, minute, second, ms0)
        end_dt = dt_for(sel_date, hour, minute, second, ms1)

    else:
        st.write("Enter exact Start/End in format: yyyy-mm-dd hh:mm:ss:ms")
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
                st.error("End time must be greater than start time.")
                return
        except Exception as e:
            st.error(f"Invalid Start/End: {e}")
            return

    st.markdown("### Selected window")
    st.write("Start:", start_dt)
    st.write("End:", end_dt)

    # Filter interpolated data to the selected window
    mask = (interp["Datetime"] >= pd.Timestamp(start_dt)) & (interp["Datetime"] <= pd.Timestamp(end_dt))
    df_win = interp.loc[mask].copy()

    if df_win.empty:
        st.warning("No data points exist in this time window.")
        return

    # -----------------------------
    # C) Plot options
    # -----------------------------
    st.markdown("## 2) Plot options")

    p1, p2, p3, p4 = st.columns([1, 1, 1, 2])
    with p1:
        # Default = Min/Max because user wants NO CUTTING
        y_mode = st.selectbox("Y-axis scaling", ["Min/Max", "Robust", "Auto"], index=0)
    with p2:
        show_markers = st.checkbox("Show markers", value=True)
    with p3:
        y_pad_pct = st.slider("Y padding (%)", 0, 50, 10, 1)
    with p4:
        max_points = st.number_input("Max points to draw (plot only)", value=200000, min_value=5000, step=5000)

    # Optional manual Y range (sometimes useful for debugging)
    use_manual_y = st.checkbox("Manually set Y range (strongest way to avoid clipping)", value=False)

    # Decimate only for plotting performance
    df_plot, stride = decimate(df_win, int(max_points))
    if stride > 1:
        st.info(f"Plot downsampled: every {stride}th point used ({len(df_plot):,} points drawn).")
    else:
        st.info(f"Plotting all points in window: {len(df_plot):,}")

    st.caption("Tip: Drag on the plot to PAN (including up/down Y-axis). Mouse wheel zoom is enabled. Use the range slider under X-axis to scroll time.")

    # -----------------------------
    # D) Make plots (Voltage / Current / Power)
    # -----------------------------
    tabs = st.tabs(["Time vs Voltage", "Time vs Current", "Time vs Power"])

    # Helper: create a manual y-range slider for a given column
    def manual_y_slider_for(col_name: str) -> Optional[Tuple[float, float]]:
        if not use_manual_y:
            return None
        arr = df_plot[col_name].to_numpy(dtype=float)
        arr = arr[np.isfinite(arr)]
        if arr.size == 0:
            return None
        lo = float(arr.min())
        hi = float(arr.max())
        if lo == hi:
            lo -= 1.0
            hi += 1.0
        return st.slider(f"Manual Y range for {col_name}", min_value=lo, max_value=hi, value=(lo, hi))

    with tabs[0]:
        man = manual_y_slider_for("Voltage(V)")
        fig = make_plot(df_plot, "Voltage(V)", "Time vs Voltage", y_mode, show_markers, y_pad_pct, manual_y=man)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": True, "scrollZoom": True})

    with tabs[1]:
        man = manual_y_slider_for("Current(A)")
        fig = make_plot(df_plot, "Current(A)", "Time vs Current", y_mode, show_markers, y_pad_pct, manual_y=man)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": True, "scrollZoom": True})

    with tabs[2]:
        man = manual_y_slider_for("Power(W)")
        fig = make_plot(df_plot, "Power(W)", "Time vs Power", y_mode, show_markers, y_pad_pct, manual_y=man)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": True, "scrollZoom": True})


# =============================================================================
# 12) Router (simple two-page app)
# =============================================================================
if st.session_state.ui_page == "visualise":
    render_visualise()
else:
    render_main()
