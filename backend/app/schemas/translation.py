"""A-51: second language and hospital-maintained translations."""
import uuid
from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

TranslationKind = Literal["medicine", "frequency", "timing", "route", "label"]


class LanguageOption(BaseModel):
    code: str
    name: str
    native_name: str


class LanguageSettings(BaseModel):
    second_language: Optional[str] = None
    supported: List[LanguageOption] = []


class LanguageSettingsUpdate(BaseModel):
    second_language: Optional[str] = None  # None / "" / "en" = English only


class StandardKey(BaseModel):
    kind: TranslationKind
    source_key: str
    description: str


class TranslationUpsert(BaseModel):
    language: str = Field(min_length=2, max_length=10)
    kind: TranslationKind
    source_key: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=500)


class TranslationRead(BaseModel):
    id: uuid.UUID
    language: str
    kind: str
    source_key: str
    text: str
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class TranslationCatalogue(BaseModel):
    language: str
    standard_keys: List[StandardKey]
    translations: List[TranslationRead]
    missing: Dict[str, List[str]]  # standard keys per kind with no translation yet
