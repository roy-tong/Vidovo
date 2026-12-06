from uep.receipts import GateStatus, SemanticMapping, TranslationReceipt


def test_semantic_mapping_and_validation_status_stay_independent():
    receipt = TranslationReceipt(
        target_application="premiere",
        delivery_level="E1",
        semantics=[SemanticMapping(object_id="shot_001", feature="virtual_camera", mapping="BAKED")],
    )

    assert receipt.semantics[0].mapping == "BAKED"
    assert receipt.gates.visual_parity == GateStatus.UNCHECKED
    assert receipt.gates.host_verification == GateStatus.UNCHECKED
    assert receipt.overall == "PARTIAL"
