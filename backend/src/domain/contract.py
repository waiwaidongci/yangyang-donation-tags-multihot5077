"""Input contract for 社区衣物捐赠成包匹配."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-donation-tags-multihot'
TITLE = '社区衣物捐赠成包匹配'
METHOD = '多标签指示编码（MultiLabelBinarizer）'
TEAM = '菱湾社区互助站两处捐赠点和五名成包志愿者'
WORKFLOW = '接受捐赠时逐件打暖层、易穿脱、带帽等纸签，领用单可同时有多个必需特征。手工按首个标签找货会漏查辅标签，常用标签和临时标签混杂，先挑单也可能抢走后一单唯一合适的衣物。'
DOWNSTREAM = '交接固定顺序的多标签位图、词表覆盖及按装包人数和库存稀缺度安排的一件对一单取货表。'
RESOURCE = 'clothing-bundle-cards'
SAMPLE_FILE = 'lingwan-donation-bundles-s24.json'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    kind: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    size_band: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    tags: str = Field(min_length=1, max_length=512, pattern=r"^[A-Za-z0-9._-]+$")
    queue_days: int = Field(ge=0, le=90)
    priority: int = Field(ge=0, le=3)
    location: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    min_stock_support: int = Field(3, ge=1, le=15)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
