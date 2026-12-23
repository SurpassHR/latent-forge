from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dataset_config_offers_linked_i2i_type():
    flow = (ROOT / "frontend/src/types/flow.ts").read_text(encoding="utf-8")
    modal = (
        ROOT / "frontend/src/components/modals/DatasetConfigModal.tsx"
    ).read_text(encoding="utf-8")

    assert "type: 'i2i_linked'" in flow
    assert "label: 'I2I 关联数据集'" in flow
    assert "datasetType: 'i2i'" in flow
    assert "DATASET_CONFIG_TYPE_OPTIONS" in modal
    assert "isLinkedI2iChoice" in modal
    assert "i2iSourceMode={" in modal
    assert "linkedI2iMissingSources" in modal
