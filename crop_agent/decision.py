"""The decision policy is independent of the UI, photo reader and database."""

from dataclasses import dataclass, field, replace

from .weather import WeatherEvidence

PhotoRegion = tuple[int, int, int, int]

FINDINGS = {
    "unknown": "未判定",
    "suspected": "现场观察支持疑似",
    "not_seen": "未见典型症状",
    "confirmed": "植保人员已现场确认",
}
ACTIONS = {
    "observe": "继续观察",
    "recheck": "优先复查",
    "expert": "提交植保人员",
}
STATES = {
    "pending": "待核实",
    "suspected": "疑似发病",
    "not_seen": "本次未发现典型症状",
    "confirmed": "植保人员已确认发病",
}
LEAF_POSITIONS = {
    "unchecked": "未检查", "unclear": "看不清", "lower": "下部叶片",
    "middle": "中部叶片", "upper": "上部叶片", "multiple": "多个叶位",
}
PUSTULE_FINDINGS = {
    "unchecked": "未检查", "unclear": "看不清", "absent": "检查后未见", "present": "现场见到",
}
CORN_RUST = "玉米普通锈病"


@dataclass(frozen=True)
class PhotoEvidence:
    name: str = ""
    quality: str = "missing"
    detail: str = "未提交照片。"
    region: PhotoRegion | None = None
    region_exposure: str | None = None


@dataclass(frozen=True)
class VisionEvidence:
    model: str
    crop: str
    status: str
    symptoms: tuple[str, ...]
    candidates: tuple[str, ...]
    limitation: str


@dataclass(frozen=True)
class FieldObservation:
    leaf_position: str = "unchecked"
    pustules: str = "unchecked"
    inspected_plants: int | None = None
    affected_plants: int | None = None

    def __post_init__(self):
        if self.leaf_position not in LEAF_POSITIONS or self.pustules not in PUSTULE_FINDINGS:
            raise ValueError("请选择有效的叶位和隆起观察结果。")
        if self.inspected_plants is None and self.affected_plants is None:
            return
        if type(self.inspected_plants) is not int or type(self.affected_plants) is not int:
            raise ValueError("检查株数和异常株数请同时填整数。")
        if not 0 <= self.affected_plants <= self.inspected_plants or self.inspected_plants == 0:
            raise ValueError("检查株数须大于零，异常株数须在 0 到检查株数之间。")

    def describe(self) -> str:
        items = [f"异常叶位 {LEAF_POSITIONS[self.leaf_position]}",
                 f"锈褐色隆起 {PUSTULE_FINDINGS[self.pustules]}"]
        if self.inspected_plants is not None:
            items.append(f"检查 {self.inspected_plants} 株，异常 {self.affected_plants} 株")
        return "｜".join(items)


@dataclass(frozen=True)
class Observation:
    finding: str = "unknown"
    covered: bool = False
    note: str = ""
    photo: PhotoEvidence = field(default_factory=PhotoEvidence)
    vision: VisionEvidence | None = None
    crop: str = ""
    field_observation: FieldObservation | None = None
    weather: WeatherEvidence | None = None

    def __post_init__(self):
        if self.finding not in FINDINGS:
            raise ValueError("未知的现场观察结果")


@dataclass(frozen=True)
class Decision:
    action: str
    state: str
    reason: str
    next_step: str
    candidates: tuple[str, ...] = ()
    evidence_note: str = ""

    @property
    def action_label(self):
        return ACTIONS[self.action]

    @property
    def state_label(self):
        return STATES[self.state]


def evaluate(observation: Observation, *, point: str, previous: Decision | None = None) -> Decision:
    """Keep candidate assessment separate from the confirmed disease state."""
    field_record, vision = observation.field_observation, observation.vision
    crop = observation.crop or (vision.crop if vision else "")
    candidates = vision.candidates if vision else ()
    evidence_note = ""
    field_positive = bool(field_record and (
        field_record.pustules == "present" or (field_record.affected_plants or 0) > 0
    ))
    conflict = ""
    if field_positive and observation.finding == "not_seen":
        conflict = "现场总评未见典型症状，但详细记录有异常。"
    elif field_positive and vision and vision.status == "no_visible_symptoms":
        conflict = "照片中未见明显异常，现场详细记录有异常。"
    if conflict:
        evidence_note = conflict
    elif crop == "玉米" and field_record and field_record.pustules == "present":
        rust = next((name for name in candidates if name in {CORN_RUST, "普通锈病"}), None)
        if rust or not candidates:
            candidates = (CORN_RUST, *(name for name in candidates if name not in {CORN_RUST, "普通锈病"}))
            evidence_note = "现场见锈褐色隆起，优先复核普通锈病及其他相似病害。"
        else:
            evidence_note = "现场见锈褐色隆起，图像给出其他候选。请复核同一叶片正反面。"
    elif crop == "玉米" and field_record and field_record.pustules == "absent":
        if any(name in {CORN_RUST, "普通锈病"} for name in candidates):
            evidence_note = "现场检查未见锈褐色隆起，请复核图像中的锈病候选。"

    decision = _recommend_action(
        observation, point=point, previous=previous, crop=crop, field_positive=field_positive, conflict=conflict,
    )
    return replace(decision, candidates=candidates, evidence_note=evidence_note)


def _recommend_action(observation, *, point, previous, crop, field_positive, conflict):
    if observation.finding == "confirmed":
        return Decision(
            "expert", "confirmed", "本次记录注明植保人员已现场确认发病。",
            f"将 {point} 的记录交给植保人员评估处置范围，并记录后续复查安排。",
        )
    if previous and previous.state == "confirmed":
        return Decision(
            "expert", "confirmed", "已有植保人员的确认记录，本次普通巡查不能撤销该记录。",
            f"请植保人员结合 {point} 的新结果更新处置或复查安排。",
        )
    if conflict:
        return Decision(
            "recheck", "pending", conflict,
            f"复查 {point}：核对照片与记录是否对应同一植株，检查异常叶片正反面并回传结果。",
        )
    field_record = observation.field_observation
    suspected = observation.finding == "suspected" or (observation.finding == "unknown" and field_positive)
    wet_weather = crop == "玉米" and observation.weather and observation.weather.sustained_wet == "yes"
    if previous and suspected and (observation.finding == "suspected" or previous.state == "suspected"):
        return Decision(
            "expert", "suspected", "复查人员仍观察到疑似症状，需要植保人员现场鉴别。",
            f"提交 {point} 的照片和巡查记录，请植保人员确认病情；记录未查的周边样点。",
        )
    if observation.finding == "not_seen" and observation.covered:
        if wet_weather:
            return Decision(
                "observe", "not_seen", "已查周边且未见典型症状。巡查前一周天气记录显示有持续湿润。",
                f"保留 {point} 的采样记录，提前安排下一次巡查并记录有无新症状。",
            )
        return Decision(
            "observe", "not_seen", "现场记录未见典型症状，且记录了周边样点的检查。",
            f"保留 {point} 的采样记录，安排下一次常规观察；发现新症状时重新评估。",
        )

    reasons = []
    steps = []
    if observation.finding == "suspected":
        reasons.append("现场巡查记录了疑似症状")
    elif suspected:
        reasons.append("现场详细记录有异常，病种待核实")
    elif observation.finding == "not_seen":
        reasons.append("已查位置未见典型症状")
    else:
        reasons.append("现场症状尚未判定")
    if observation.photo.region_exposure == "dark":
        reasons.append("框选的叶片区域偏暗")
        steps.append("在光线均匀处补拍该叶片近照")
    elif observation.photo.region_exposure == "bright":
        reasons.append("框选的叶片区域过亮")
        steps.append("避开反光后补拍该叶片近照")
    elif observation.photo.quality == "limited":
        reasons.append("照片质量受限")
        steps.append("补拍清楚的叶片近照")
    elif observation.photo.quality == "missing":
        reasons.append("没有照片可供复核")
        steps.append("补交叶片近照")
    elif observation.vision and observation.vision.status in {"no_leaf", "unclear"}:
        reasons.append("AI 未能从选区取得可用的叶片证据")
        steps.append("重新框选清晰的叶片，必要时补拍")
    if crop == "玉米" and field_record:
        if field_record.pustules in {"unchecked", "unclear"}:
            steps.append("查看异常叶片正反面是否有锈褐色隆起")
        elif field_record.pustules == "present":
            steps.append("记录锈褐色隆起的叶位并拍下叶片正反面")
        if field_record.leaf_position in {"unchecked", "unclear"}:
            steps.append("记录异常主要出现的叶位")
        if field_record.inspected_plants is not None:
            reasons.append(f"检查 {field_record.inspected_plants} 株，发现 {field_record.affected_plants} 株异常")
    if not observation.covered:
        reasons.append("周边采样覆盖不足")
        steps.append("检查周边样点并记录覆盖情况")
    if wet_weather:
        reasons.append("巡查前一周天气记录显示有持续湿润")
        steps.append("优先安排较早的现场复查")
    steps.append("回传现场观察结果")
    state = "suspected" if suspected else "pending"
    return Decision("recheck", state, "；".join(reasons) + "。", f"复查 {point}：{'，'.join(steps)}。")
