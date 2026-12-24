from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


MAX_WINDOW_S = 300
MAX_TRIAL_S = 3600
MAX_LOCAL_WINDOW_S = 120
EPSILON_S = 0.000002


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    channel: str = Field(min_length=1, max_length=128)
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)


class LocalDetectorWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_seconds: int = Field(strict=True, ge=1, le=MAX_LOCAL_WINDOW_S)


class EvaluationCleanup(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    scope: Literal["all", "range"]
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_range(self):
        if self.scope == "all":
            if self.start_s is not None or self.end_s is not None:
                raise ValueError("全部清理不接受时间范围")
        elif self.start_s is None or self.end_s is None or self.end_s <= self.start_s:
            raise ValueError("请选择有效的起止时间，结束时间应晚于开始时间")
        return self


class DetectionReport(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    report_id: str = Field(pattern=r"^[a-zA-Z0-9_-]+$", max_length=128)
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)
    predictions: list[Prediction] = Field(max_length=1900)
    received_samples: int | None = Field(default=None, ge=0)
    detector_version: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_window(self):
        if not 0 < self.end_s - self.start_s <= MAX_WINDOW_S:
            raise ValueError(f"报告窗口必须大于 0 且不超过 {MAX_WINDOW_S} 秒")
        if any(not self.start_s <= alarm.start_s < alarm.end_s <= self.end_s for alarm in self.predictions):
            raise ValueError("预测必须是报告窗口内的非空区间")
        return self


class AgentTrialReport(BaseModel):
    """Internal only. One score across all devices on a common time window."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    report_id: str
    session_ids: list[str] = Field(min_length=1, max_length=64)
    start_s: float
    end_s: float
    predictions: list[Prediction]
    detector_version: str
    monitor_metrics: dict


class ReportConflict(ValueError):
    pass


class ReportCleared(ValueError):
    pass


class IncompleteWindow(ValueError):
    pass
