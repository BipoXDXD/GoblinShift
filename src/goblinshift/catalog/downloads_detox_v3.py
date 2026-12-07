"""Parâmetros do downloads-detox v3 como modelo Pydantic estrito (ADR 077).

Adiciona `name_case` (`preserve` / `slug`) e `name_template` com lista fechada de placeholders
(`{index}`, `{name}`, `{kind}`), mantendo `name_prefix` exclusivo de `name_mode=indexed` e
recusando `name_template` junto de `name_mode=indexed`.
"""

from typing import Annotated, Self

from pydantic import ConfigDict, Field, Strict, field_validator, model_validator

from goblinshift.catalog.downloads_detox_v2 import DownloadsDetoxV2Parameters
from goblinshift.processing.downloads_detox import (
    MAX_NAME_TEMPLATE_CHARS,
    InvalidParametersError,
    NameCase,
    Params,
)

type NameTemplate = Annotated[str, Field(min_length=1, max_length=MAX_NAME_TEMPLATE_CHARS)]


class DownloadsDetoxV3Parameters(DownloadsDetoxV2Parameters):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, title="DownloadsDetoxV3Parameters"
    )

    name_case: Annotated[NameCase, Strict(False)] = NameCase.PRESERVE
    name_template: NameTemplate | None = None

    @field_validator("name_template")
    @classmethod
    def _name_template_rules(cls, template: str | None) -> str | None:
        if template is not None:
            try:
                Params(name_template=template)
            except InvalidParametersError as error:
                raise ValueError(str(error)) from None
        return template

    @model_validator(mode="after")
    def _whole_v3_rules(self) -> Self:
        try:
            self.to_params()
        except InvalidParametersError as error:
            raise ValueError(str(error)) from None
        return self

    def to_params(self) -> Params:
        return Params(
            deduplicate=self.deduplicate,
            group_by=self.group_by,
            name_mode=self.name_mode,
            name_prefix=self.name_prefix,
            name_case=self.name_case,
            name_template=self.name_template,
        )
