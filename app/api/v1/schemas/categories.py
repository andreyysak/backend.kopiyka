from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Icon = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name = Field(examples=["Кава"])
    icon: Icon | None = Field(default=None, examples=["☕"])
    color: Color | None = Field(default=None, examples=["#8D6E63"])


class CategoryUpdate(BaseModel):
    """Only the fields present are changed; `icon` and `color` can be cleared with null."""

    model_config = ConfigDict(extra="forbid")

    name: Name | None = Field(default=None, examples=["Кава"])
    icon: Icon | None = Field(default=None, examples=["☕"])
    color: Color | None = Field(default=None, examples=["#8D6E63"])

    @model_validator(mode="after")
    def _name_cannot_be_cleared(self) -> Self:
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class CategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str = Field(examples=["Продукти"])
    icon: str | None = Field(examples=["🛒"])
    color: str | None = Field(examples=["#4CAF50"])
    is_system: bool
    is_archived: bool
