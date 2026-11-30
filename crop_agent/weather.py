"""Weather recorded by the operator for the days before a field visit."""

from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite

WET_CONDITIONS = {"unknown": "无法判断", "no": "记录未显示", "yes": "记录显示有"}


@dataclass(frozen=True)
class WeatherEvidence:
    visit_date: str
    source: str
    rainfall_mm: float | None = None
    temperature_c: float | None = None
    relative_humidity_pct: float | None = None
    sustained_wet: str = "unknown"

    def __post_init__(self):
        try:
            visit = date.fromisoformat(self.visit_date)
            if visit.isoformat() != self.visit_date:
                raise ValueError
            visit - timedelta(days=7)
        except (OverflowError, ValueError) as exc:
            raise ValueError("巡查日期请使用 YYYY-MM-DD 格式并填写有效日期。") from exc
        if not self.source.strip():
            raise ValueError("请填写天气记录来源及对应站点或地点。")
        if self.sustained_wet not in WET_CONDITIONS:
            raise ValueError("请选择天气记录是否显示持续湿润。")
        measurements = (self.rainfall_mm, self.temperature_c, self.relative_humidity_pct)
        if all(value is None for value in measurements) and self.sustained_wet == "unknown":
            raise ValueError("请至少填写一项天气观测，或记录是否出现持续湿润。")
        if any(value is not None and not isfinite(value) for value in measurements):
            raise ValueError("天气数值须为有限数字。")
        if self.rainfall_mm is not None and self.rainfall_mm < 0:
            raise ValueError("累计降雨量须大于或等于 0。")
        if self.relative_humidity_pct is not None and not 0 <= self.relative_humidity_pct <= 100:
            raise ValueError("平均相对湿度须在 0 到 100 之间。")

    def describe(self) -> str:
        visit = date.fromisoformat(self.visit_date)
        start, end = visit - timedelta(days=7), visit - timedelta(days=1)
        items = [f"巡查日 {visit}｜天气时段 {start} 至 {end}｜来源 {self.source}"]
        for label, value, unit in (
            ("累计降雨", self.rainfall_mm, "mm"),
            ("平均气温", self.temperature_c, "℃"),
            ("平均相对湿度", self.relative_humidity_pct, "%"),
        ):
            if value is not None:
                items.append(f"{label} {value:g} {unit}")
        items.append(f"持续湿润 {WET_CONDITIONS[self.sustained_wet]}")
        return "｜".join(items)
