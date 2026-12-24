"""Close targets for the preregistered VO extensions of batch 18."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .core import MarketData
from .vo_v_recovery import build_active_vo_weights

_RISK = (14, 21, 28)
_DRAWDOWN = (15, 20, 25)
_GREEN = (84, 126, 168)
_VARIANCE = (10, 15, 20)
_PARTICIPATION = (25, 50, 75)
_BREAKOUT = (10, 20, 30)

_BOTH = {
    "peak": "d20",
    "green": "n126",
    "joint": "d20",
    "varcap": "p15",
    "blend": "n21",
    "switch": "d20",
    "brake": "n21",
    "wait": "d20",
    "floor": "p50",
    "relief": "n21",
    "breakout": "n20",
}
REPRESENTATIVES = {
    "monthly_vol": "n21",
    "monthly_var": "p15",
    "monthly_steps": "n21",
    **{
        f"{base}_{key}": value
        for base in ("vo", "active")
        for key, value in _BOTH.items()
    },
    "active_peakaddon": "d20",
    "active_greenaddon": "n126",
}


def _monthly(values: pd.Series, month_end: pd.Series) -> pd.Series:
    return values.where(month_end).ffill()


def _month_variation(returns: pd.Series, month_end: pd.Series) -> pd.Series:
    """Sum of demeaned squared daily returns, excluding the partial first month."""
    month = returns.index.to_period("M")
    groups = returns.groupby(month)
    # An expanding calculation keeps every observation causal even mid-month.
    variance = groups.expanding().var(ddof=0).droplevel(0)
    variation = variance * (groups.cumcount() + 1)
    return _monthly(variation.where(month != month[0]), month_end)


def _steps(vol: pd.Series) -> pd.Series:
    values = np.select([vol <= 0.20, vol <= 0.30], [1.0, 0.5], default=0.0)
    return pd.Series(values, index=vol.index).where(vol.notna(), 1.0)


def _wait(base: pd.Series, blocked: pd.Series) -> pd.Series:
    # A permitted close starts a new group. Until the next one, allow cuts only.
    return base.groupby((~blocked).cumsum()).cummin()


def _breakout(base: pd.Series, close: pd.Series, n: int) -> pd.Series:
    previous = close.shift().rolling(n)
    enter = close > previous.max()
    reset = (base == 1.0) | (close < previous.min())
    state = pd.Series(np.nan, index=base.index).mask(enter, 0.5).mask(reset, 0.0)
    return (base + state.ffill().fillna(0.0)).clip(upper=1.0)


def build(data: MarketData, month_end: pd.Series) -> dict[str, pd.Series]:
    """Return unshifted daily targets. Supply confirmed exchange month ends only.

    The active reference has its own hypothetical next-open entry and stop.
    Filtering its exposure never feeds final account fills back into that signal.
    """
    index = data.index
    if (
        index.empty
        or not index.equals(month_end.index)
        or not pd.api.types.is_bool_dtype(month_end)
        or month_end.isna().any()
    ):
        raise ValueError("expected an aligned boolean month-end mask")
    _, active, vo = build_active_vo_weights(data)
    targets = {"vo": vo, "active": active}
    qqq = data.qqq.loc[index]
    close = qqq["Close"]
    returns = close.pct_change(fill_method=None)
    daily_vol = {n: returns.rolling(n).std(ddof=1) * np.sqrt(252) for n in _RISK}
    variation = _month_variation(returns, month_end)
    for n, vol in daily_vol.items():
        monthly = _monthly(vol, month_end)
        targets[f"monthly_vol__n{n}"] = (0.20 / monthly).clip(upper=1.0).fillna(1.0)
        targets[f"monthly_steps__n{n}"] = _steps(monthly)
    for p in _VARIANCE:
        weight = (p / 100) ** 2 / 12 / variation
        targets[f"monthly_var__p{p}"] = weight.clip(upper=1.0).fillna(1.0)

    # Compare *after* carrying forward the observations. NaN means neither
    # adverse nor favourable, so no filter or floor applies during warm-up.
    ratio = _monthly(close / close.rolling(252).max(), month_end)
    green_days = (close > qqq["Open"]).astype(float)
    green = {n: _monthly(green_days.rolling(n).mean(), month_end) for n in _GREEN}
    for d in _DRAWDOWN:
        targets[f"active_peakaddon__d{d}"] = active.mask(ratio < (100 - d) / 100, vo)
    for n in _GREEN:
        targets[f"active_greenaddon__n{n}"] = active.mask(green[n] <= 0.5, vo)

    for name, base in (("vo", vo), ("active", active)):
        for d in _DRAWDOWN:
            far = ratio < (100 - d) / 100
            targets[f"{name}_peak__d{d}"] = base.mask(far, 0.0)
            targets[f"{name}_joint__d{d}"] = base.mask(
                far & (green[126] <= 0.5), (base - 0.5).clip(lower=0.0)
            )
            targets[f"{name}_switch__d{d}"] = base.mask(
                far & variation.notna(), targets["monthly_var__p15"]
            )
            targets[f"{name}_wait__d{d}"] = _wait(base, far)
        for n in _GREEN:
            targets[f"{name}_green__n{n}"] = base.mask(green[n] <= 0.5, base / 2)
        for p in _VARIANCE:
            targets[f"{name}_varcap__p{p}"] = np.minimum(
                base, targets[f"monthly_var__p{p}"]
            )
        for n, vol in daily_vol.items():
            blend = (base + targets[f"monthly_vol__n{n}"]) / 2
            targets[f"{name}_blend__n{n}"] = blend.where(
                _monthly(vol, month_end).notna(), base
            )
            targets[f"{name}_brake__n{n}"] = base.mask(vol > 0.30, base.clip(upper=0.5))
            relief = (vol < vol.shift(n)) & (close > close.shift(n))
            targets[f"{name}_relief__n{n}"] = base.mask(
                relief, (base + 0.5).clip(upper=1.0)
            )
        for p in _PARTICIPATION:
            targets[f"{name}_floor__p{p}"] = base.mask(
                (ratio >= 0.80) & (green[126] > 0.5), base.clip(lower=p / 100)
            )
        for n in _BREAKOUT:
            targets[f"{name}_breakout__n{n}"] = _breakout(base, close, n)
    return targets
