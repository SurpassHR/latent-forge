"""Request schemas matching the desktop frontend contracts."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator


class CropBoxIn(BaseModel):
    x: float
    y: float
    w: float
    h: float


class AssetPatchIn(BaseModel):
    title: str | None = None
    favorite: bool | None = None
    collectionId: str | None = None
    caption: str | None = None
    description: str | None = None


class AssetI2iInstructionIn(BaseModel):
    collectionId: str
    instruction: str = ""


class BatchAssetIdsIn(BaseModel):
    assetIds: list[str] = Field(default_factory=list)


class PermanentDeleteIn(BaseModel):
    assetIds: list[str] = Field(default_factory=list)
    collectionIds: list[str] = Field(default_factory=list)


class MoveAssetsIn(BaseModel):
    assetIds: list[str] = Field(default_factory=list)
    collectionId: str | None = None


class PromptGenerateIn(BaseModel):
    prompt: str = ""
    mode: Literal["image", "video"] = "image"
    aspectRatio: str = "2:3"
    model: str = "Flux.1 Dev"
    resolution: str = "1K"
    thinkingLevel: Literal["low", "medium", "high"] = "medium"
    count: int = 1
    collectionId: str | None = None
    ingredientIds: list[str] = Field(default_factory=list)


DatasetType = Literal["normal", "t2i", "i2i", "i2i_val", "annotation"]


class AnnotationGeometryIn(BaseModel):
    kind: Literal["seg", "bbox"]
    x: float | None = None
    y: float | None = None
    w: float | None = None
    h: float | None = None
    points: list[list[float]] | None = None

    @model_validator(mode="after")
    def _validate_normalized_geometry(self) -> "AnnotationGeometryIn":
        eps = 1e-6
        if self.kind == "bbox":
            if self.points is not None:
                raise ValueError("bbox 不能包含 points")
            values = (self.x, self.y, self.w, self.h)
            if any(value is None for value in values):
                raise ValueError("bbox 需要 x, y, w, h（归一化 0..1）")
            x, y, w, h = (float(value) for value in values)  # type: ignore[arg-type]
            if x < -eps or y < -eps or w <= 0 or h <= 0:
                raise ValueError("bbox 的 x/y/w/h 必须有效且 w/h > 0")
            if x + w > 1 + eps or y + h > 1 + eps:
                raise ValueError("bbox 必须位于归一化坐标 [0,1] 内")
            return self

        if any(value is not None for value in (self.x, self.y, self.w, self.h)):
            raise ValueError("seg 不能包含 bbox 字段")
        points = self.points or []
        if len(points) < 3:
            raise ValueError("seg 至少需要 3 个归一化坐标点")
        for point in points:
            if len(point) != 2:
                raise ValueError("seg 每个点必须是 [x, y]")
            if not all(-eps <= float(value) <= 1 + eps for value in point):
                raise ValueError("seg 坐标必须在 [0,1] 内")
        return self

    def normalized(self) -> dict[str, Any]:
        eps = 1e-6

        def _clamp(value: float) -> float:
            return 0.0 if value < 0 else 1.0 if value > 1 else value

        if self.kind == "bbox":
            return {
                "kind": "bbox",
                "x": _clamp(float(self.x or 0.0)),
                "y": _clamp(float(self.y or 0.0)),
                "w": _clamp(float(self.w or 0.0)),
                "h": _clamp(float(self.h or 0.0)),
            }
        return {
            "kind": "seg",
            "points": [[_clamp(float(x)), _clamp(float(y))] for x, y in (self.points or [])],
        }


class DetectionAnnotationIn(BaseModel):
    assetId: str
    label: str
    geometry: AnnotationGeometryIn
    confidence: float | None = None
    model: str = ""
    sourceRun: str = ""
    reviewed: bool = False

    @model_validator(mode="after")
    def _validate_confidence(self) -> "DetectionAnnotationIn":
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValueError("confidence 必须在 0..1 之间")
        return self


class AnnotationDatasetCreateIn(BaseModel):
    name: str = "标注数据集"
    parentId: str | None = None
    sourceCollectionId: str | None = None
    model: str = ""
    sourceRun: str = ""
    detections: list[DetectionAnnotationIn] = Field(default_factory=list)
    assetIds: list[str] = Field(default_factory=list)


class AnnotationCreateIn(BaseModel):
    assetId: str
    label: str
    geometry: AnnotationGeometryIn
    confidence: float | None = None
    model: str = ""
    sourceRun: str = ""
    reviewed: bool = False

    @model_validator(mode="after")
    def _validate_confidence(self) -> "AnnotationCreateIn":
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValueError("confidence 必须在 0..1 之间")
        return self


class AnnotationPatchIn(BaseModel):
    label: str | None = None
    geometry: AnnotationGeometryIn | None = None
    confidence: float | None = None
    model: str | None = None
    sourceRun: str | None = None
    reviewed: bool | None = None

    @model_validator(mode="after")
    def _validate_confidence(self) -> "AnnotationPatchIn":
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValueError("confidence 必须在 0..1 之间")
        return self


class CollectionCreateIn(BaseModel):
    name: str = "未命名的集合"
    parentId: str | None = None
    datasetType: DatasetType = "normal"
    sourceCollectionIds: list[str] | None = None


class CollectionFromSelectionIn(BaseModel):
    name: str = "未命名的集合"
    assetIds: list[str] = Field(default_factory=list)
    parentId: str | None = None
    datasetType: DatasetType = "normal"


class CollectionPatchIn(BaseModel):
    name: str | None = None
    parentId: str | None = None
    favorite: bool | None = None
    expanded: bool | None = None
    datasetType: DatasetType | None = None
    triggerWord: str | None = None
    scheme: Literal["anime_character", "real_person", "style", "scenery"] | None = None
    captionMode: Literal["long", "short", "tags"] | None = None
    sourceCollectionIds: list[str] | None = None


class CollectionExportIn(BaseModel):
    prependTrigger: bool = True
    includeImages: bool = False


class AnnotationExportIn(BaseModel):
    includeImages: bool = False


class AnnotationMigrationIn(BaseModel):
    dryRun: bool = True


class CollectionTransferIn(BaseModel):
    targetCollectionId: str | None = None
    mode: Literal["copy", "move"] = "copy"
    includeSubcollections: bool = True


class CollectionDuplicateIn(BaseModel):
    parentId: str | None = None
    name: str | None = None
    includeSubcollections: bool = True


class UpscaleIn(BaseModel):
    assetIds: list[str] = Field(default_factory=list)
    scale: Literal["2x", "4x"] = "2x"
    allowLocalFallback: bool = True
    quiet: bool = False


class CaptionOpsIn(BaseModel):
    assetIds: list[str] = Field(default_factory=list)
    modelName: str | None = None
    mode: Literal["long", "short", "tags"] = "long"


class ServerCreateIn(BaseModel):
    kind: Literal["fizgig", "modal", "colab", "comfyui", "caption"]
    name: str
    url: str
    gpu: str | None = None
    modelName: str | None = None
    autoStopIdle: bool | None = None
    token: str | None = None
    password: str | None = None
    activate: bool = True
    config: dict[str, Any] | None = None


class ServerPatchIn(BaseModel):
    name: str | None = None
    url: str | None = None
    gpu: str | None = None
    autoStopIdle: bool | None = None
    modelName: str | None = None
    token: str | None = None
    clearToken: bool | None = None
    password: str | None = None
    clearPassword: bool | None = None
    config: dict[str, Any] | None = None


class TrainingEnqueueIn(BaseModel):
    datasetId: str
    trainMode: Literal["auto", "t2i", "i2i"] = "auto"
    family: str = ""
    loraName: str = ""
    targetLora: str = ""
    serverId: str
    rank: int = 16
    epochs: int = 20
    megapixels: str = "1.0"
    sampleAtFirst: bool = False
    valCollectionId: str | None = None
    samplePrompts: list[str] = Field(default_factory=list)
    sampleRefCollectionId: str | None = None
    sampleRefAssetIds: list[str] = Field(default_factory=list)
    samplePairing: Literal["one_to_one", "matrix", "first_only"] = "one_to_one"
    sampleMaxOutputs: int = 6
    sampleEveryNEpochs: int = 0
    preset: str = ""
    overrides: dict[str, Any] = Field(default_factory=dict)
    shutdownAfterTrain: bool = False


class TrainingShutdownPatchIn(BaseModel):
    enabled: bool


class TrainingStopIn(BaseModel):
    releaseColab: bool | None = None


class TrainingTemplateIn(BaseModel):
    name: str
    description: str = ""
    family: str = "krea2"
    trainMode: Literal["auto", "t2i", "i2i"] = "auto"
    rank: int = 16
    epochs: int = 20
    megapixels: str = "1.0"
    serverId: str = ""
    loraBase: str = ""
    loraVersion: str = "v1"
    preset: str = ""
    overrides: dict[str, Any] = Field(default_factory=dict)
    sampleAtFirst: bool = False
    shutdownAfterTrain: bool = False
    sampleMaxOutputs: int = 6
    sampleEveryNEpochs: int = 0


class TrainingTemplatePatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    family: str | None = None
    trainMode: Literal["auto", "t2i", "i2i"] | None = None
    rank: int | None = None
    epochs: int | None = None
    megapixels: str | None = None
    serverId: str | None = None
    loraBase: str | None = None
    loraVersion: str | None = None
    preset: str | None = None
    overrides: dict[str, Any] | None = None
    sampleAtFirst: bool | None = None
    shutdownAfterTrain: bool | None = None
    sampleMaxOutputs: int | None = None
    sampleEveryNEpochs: int | None = None


class TrainingTemplateSaveFromJobIn(BaseModel):
    name: str = ""
    description: str = ""


class PromptTemplateIn(BaseModel):
    name: str
    description: str = ""
    prompt: str
    model: str = ""


class PromptTemplatePatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    prompt: str | None = None
    model: str | None = None


class TrainingContinueIn(BaseModel):
    extraEpochs: int = 10
    serverId: str | None = None


class HfBackupConfigPatchIn(BaseModel):
    enabled: bool | None = None
    repo: str | None = None
    path: str | None = None
    private: bool | None = None
    modal_secret_name: str | None = None
    include: dict[str, bool] | None = None
    delete_after_upload: bool | None = None
    token: str | None = None
    clearToken: bool | None = None


class HfSyncTokenIn(BaseModel):
    serverId: str | None = None
    sshHost: str | None = None


class TrainingUploadHfIn(BaseModel):
    executor: Literal["auto", "modal-cpu", "fizgig-host"] = "auto"
    deleteAfterUpload: bool | None = None
    targetLora: str | None = None


class AgentSessionCreateIn(BaseModel):
    model: str = "Gemini 2.5 Pro"
    title: str | None = None


class AgentSessionPatchIn(BaseModel):
    model: str | None = None
    title: str | None = None


class AgentMessageCreateIn(BaseModel):
    text: str
    selectedIds: list[str] = Field(default_factory=list)
    activeCollectionId: str | None = None


class WorkspacePrefsPatchIn(BaseModel):
    projectTitle: str | None = None
    projectCoverId: str | None = None
    sidebarOrder: list[
        Literal["library", "pairing", "trash", "privacy", "training", "servers"]
    ] | None = None
    appSettings: dict[str, Any] | None = None
    promptSettings: dict[str, Any] | None = None
    agentConfig: dict[str, Any] | None = None
    workspaces: list[dict[str, Any]] | None = None


class WorkspaceCreateIn(BaseModel):
    name: str


class WorkspacePatchIn(BaseModel):
    name: str | None = None
    pinned: bool | None = None


class PairingPoolAssetsIn(BaseModel):
    side: Literal["start", "end"]
    assetIds: list[str] = Field(default_factory=list)


class PairingPoolCollectionIn(BaseModel):
    side: Literal["start", "end"]
    sourceCollectionId: str


class PairingPairCreateIn(BaseModel):
    startAssetId: str
    endAssetId: str
    instruction: str = ""


class PairingPairPatchIn(BaseModel):
    instruction: str = ""


class PairingPairPasteItemIn(BaseModel):
    startAssetId: str
    endAssetId: str
    instruction: str = ""


class PairingPairsPasteIn(BaseModel):
    pairs: list[PairingPairPasteItemIn] = Field(default_factory=list)


class ImportSourcePickIn(BaseModel):
    kind: Literal["raw", "dataset"]
    name: str
    targetName: str | None = None


class ImportExecuteIn(BaseModel):
    sources: list[ImportSourcePickIn] = Field(default_factory=list)
    customFolderPath: str | None = None
    customCollectionName: str | None = None
    trainingJobIds: list[str] = Field(default_factory=list)
    serverIds: list[str] = Field(default_factory=list)
