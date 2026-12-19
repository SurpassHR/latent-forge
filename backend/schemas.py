"""Request schemas matching the desktop frontend contracts."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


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


class BatchAssetIdsIn(BaseModel):
    assetIds: list[str] = Field(default_factory=list)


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


DatasetType = Literal["normal", "t2i", "t2i_val", "i2i", "i2i_val"]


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


class CollectionTransferIn(BaseModel):
    targetCollectionId: str | None = None
    mode: Literal["copy", "move"] = "copy"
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
    lowResTestFirst: bool = True
    sampleAtFirst: bool = True
    valCollectionId: str | None = None
    samplePrompts: list[str] = Field(default_factory=list)
    sampleRefCollectionId: str | None = None
    sampleRefAssetIds: list[str] = Field(default_factory=list)
    samplePairing: Literal["one_to_one", "matrix", "first_only"] = "one_to_one"
    sampleMaxOutputs: int = 6
    sampleEveryNEpochs: int = 2
    preset: str = ""
    overrides: dict[str, Any] = Field(default_factory=dict)
    shutdownAfterTrain: bool = False


class TrainingShutdownPatchIn(BaseModel):
    enabled: bool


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
    sidebarOrder: list[Literal["library", "pairing", "training", "servers"]] | None = None
    appSettings: dict[str, Any] | None = None
    promptSettings: dict[str, Any] | None = None
    agentConfig: dict[str, Any] | None = None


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
