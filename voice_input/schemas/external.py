"""Strict shapes for data received from files and HTTP services."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr


class TinyManifestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: StrictInt
    helpers: dict[str, Any]
    models: dict[str, Any]
    vad: dict[str, Any]


class TinyAssetInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    size: StrictInt
    sha256: StrictStr
    path: StrictStr | None = None
    url: StrictStr | None = None


class ReleaseAssetInput(BaseModel):
    model_config = ConfigDict(strict=True)

    package_id: str = Field(alias="PackageId")
    version: str = Field(alias="Version")
    kind: str = Field(alias="Type")
    filename: str = Field(alias="FileName")
    digest: str = Field(alias="SHA256")
    size: int = Field(alias="Size")


class ReleaseFeedInput(BaseModel):
    model_config = ConfigDict(strict=True)

    assets: list[ReleaseAssetInput] = Field(alias="Assets", min_length=1, max_length=1)


class ChatMessageInput(BaseModel):
    model_config = ConfigDict(strict=True)

    content: str | None = Field(repr=False)


class ChatChoiceInput(BaseModel):
    model_config = ConfigDict(strict=True)

    message: ChatMessageInput
    finish_reason: str | None = None


class ChatResponseInput(BaseModel):
    model_config = ConfigDict(strict=True)

    choices: list[ChatChoiceInput] = Field(min_length=1)
