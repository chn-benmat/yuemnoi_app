"""ส่วนของ interpretation policy ที่ยังตรวจ schema อยู่ (ไฟล์ policy ที่อนุมัติแล้วยังมีฟิลด์นี้)"""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GuidanceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class QuestionnaireChoicePolicy(GuidanceModel):
    regular_min: int = Field(ge=1)
    regular_max: int = Field(ge=1)
    budget_choices_per_period: int = Field(ge=1)
    budget_period_labels: list[str] = Field(min_length=1)

    @property
    def budget_total(self):
        return self.budget_choices_per_period * len(self.budget_period_labels) + 1

    @model_validator(mode='after')
    def consistent_counts(self):
        if self.regular_min > self.regular_max:
            raise ValueError('Minimum choices exceed maximum choices')
        if (any(not label.strip() for label in self.budget_period_labels)
                or len(set(self.budget_period_labels)) != len(self.budget_period_labels)):
            raise ValueError('Budget periods must be nonempty and distinct')
        return self
