"""Strict input contracts shared by HTTP, CLI and MCP."""

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class ProjectInput(InputModel):
    name: str = Field(min_length=1, max_length=120)
    brief: str = Field(default="", max_length=12000)
    target_engine: Literal["godot", "phaser", "generic"] = "godot"
    budget_usd: float = Field(default=20, ge=0, le=1000000)


class Rule(InputModel):
    id: str = Field(min_length=1, max_length=100)
    scope: Literal["project", "category", "family", "entity"] = "project"
    target: str = Field(default="*", max_length=120)
    strength: Literal["must", "should"] = "must"
    instruction: str = Field(min_length=1, max_length=2000)
    reason: str = Field(default="", max_length=2000)


class Reference(InputModel):
    object_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    role: Literal["style", "identity", "composition", "context"]
    label: str = Field(default="", max_length=200)


class StyleSpec(InputModel):
    summary: str = Field(default="", max_length=6000)
    palette: list[str] = Field(default_factory=list, max_length=64)
    rules: list[Rule] = Field(default_factory=list, max_length=200)
    references: list[Reference] = Field(default_factory=list, max_length=20)
    tokens: dict[str, Any] = Field(default_factory=dict)

    @field_validator("palette")
    @classmethod
    def valid_palette(cls, values):
        if any(not re.fullmatch(r"#[0-9a-fA-F]{6}", item) for item in values):
            raise ValueError("Palette values must be #RRGGBB colors")
        return [v.lower() for v in values]

    @model_validator(mode="after")
    def unique_rules(self):
        ids = [r.id for r in self.rules]
        if len(set(ids)) != len(ids):
            raise ValueError("Rule IDs must be unique")
        return self


class StyleInput(InputModel):
    name: str = Field(min_length=1, max_length=120)
    spec: StyleSpec


class AnimationSpec(InputModel):
    columns: int = Field(default=1, ge=1, le=1024)
    rows: int = Field(default=1, ge=1, le=1024)
    frame_count: int | None = Field(default=None, ge=1, le=1024)
    fps: float = Field(default=12, gt=0, le=120)
    name: str = Field(default="default", pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    loop: bool = True

    @model_validator(mode="after")
    def grid(self):
        count = self.columns * self.rows
        if count > 1024 or (self.frame_count is not None and self.frame_count > count):
            raise ValueError("Animation frame count exceeds its grid or the 1024-cell limit")
        return self


class AssetSpec(InputModel):
    width: int = Field(default=128, ge=8, le=4096)
    height: int = Field(default=128, ge=8, le=4096)
    transparent: bool = True
    background: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    pixel_art: bool = False
    palette_policy: Literal["advisory", "exact"] = "advisory"
    pivot: list[float] = Field(default_factory=lambda: [0.5, 0.5], min_length=2, max_length=2)
    prompt: str = Field(default="", max_length=12000)
    negative_prompt: str = Field(default="", max_length=6000)
    recipe: str = Field(default="potion", max_length=100)
    max_colors: int | None = Field(default=None, ge=2, le=4096)
    min_occupancy: float | None = Field(default=None, ge=0, le=1)
    max_occupancy: float | None = Field(default=None, ge=0, le=1)
    animation: AnimationSpec | None = None

    @field_validator("pivot")
    @classmethod
    def valid_pivot(cls, values):
        if any(not math.isfinite(v) or not 0 <= v <= 1 for v in values):
            raise ValueError("Pivot coordinates must be between 0 and 1")
        return values

    @model_validator(mode="after")
    def occupancy(self):
        if self.min_occupancy is not None and self.max_occupancy is not None:
            if self.min_occupancy > self.max_occupancy:
                raise ValueError("min_occupancy exceeds max_occupancy")
        if self.animation and (self.width % self.animation.columns or self.height % self.animation.rows):
            raise ValueError("Animation grid must divide the asset canvas exactly")
        return self


class AssetInput(InputModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(default="prop", min_length=1, max_length=80)
    family: str = Field(default="", max_length=80)
    entity: str = Field(default="", max_length=80)
    style_id: str | None = None
    canonical_id: str | None = None
    dependencies: list[str] = Field(default_factory=list, max_length=50)
    spec: AssetSpec = Field(default_factory=AssetSpec)


class GenerationInput(InputModel):
    provider: Literal["procedural", "external", "openai", "comfyui"] = "external"
    model: str = Field(default="", max_length=200)
    actor: str = Field(default="studio", min_length=1, max_length=120)
    estimated_cost: float = Field(default=0, ge=0, le=1000000)
    options: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=160)


class ImageInput(InputModel):
    filename: str = Field(default="upload.png", min_length=1, max_length=240)
    data_base64: str = Field(min_length=1, max_length=48000000)
    actor: str = Field(default="studio", min_length=1, max_length=120)
    actual_cost: float | None = Field(default=None, ge=0, le=1000000)


class ReviewInput(InputModel):
    decision: Literal["approve", "revise"]
    actor: str = Field(min_length=1, max_length=120)
    actor_type: Literal["human", "agent"] = "human"
    note: str = Field(min_length=1, max_length=6000)
    dimensions: dict[str, Any] = Field(default_factory=dict)


class ResolveInput(InputModel):
    outcome: Literal["failed"] = "failed"
    note: str = Field(min_length=1, max_length=2000)
    actual_cost: float | None = Field(default=None, ge=0, le=1000000)


class ExportInput(InputModel):
    target: Literal["godot", "phaser", "generic"] = "godot"
    asset_ids: list[str] = Field(default_factory=list, max_length=256)


class EvaluationInput(InputModel):
    name: str = Field(min_length=1, max_length=120)
    attempt_ids: list[str] = Field(min_length=2, max_length=8)
    holdout_subjects: list[str] = Field(default_factory=list, max_length=50)
    actor: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.attempt_ids)) != len(self.attempt_ids):
            raise ValueError("Candidates must be different attempts")
        subjects = [s.strip().casefold() for s in self.holdout_subjects]
        if any(not s or len(s) > 300 for s in subjects) or len(set(subjects)) != len(subjects):
            raise ValueError("Holdout subjects must be nonempty and distinct")
        self.holdout_subjects = subjects
        return self


class CandidateScore(InputModel):
    label: str = Field(min_length=1, max_length=20)
    coherence: int = Field(ge=1, le=5)
    readability: int = Field(ge=1, le=5)
    identity: int = Field(ge=1, le=5)
    note: str = Field(min_length=1, max_length=2000)


class EvaluationScores(InputModel):
    actor: str = Field(min_length=1, max_length=120)
    actor_type: Literal["human", "agent"] = "human"
    scores: list[CandidateScore] = Field(min_length=2, max_length=8)
    notes: str = Field(default="", max_length=6000)
