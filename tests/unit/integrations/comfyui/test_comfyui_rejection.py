"""A workflow ComfyUI refuses is told in plain words: a missing model file, a node not installed (F064)."""

from __future__ import annotations

import json

from engine.integrations.comfyui.comfyui_client import rejection_message

MISSING_MODEL = {
    "error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation",
              "details": "", "extra_info": {}},
    "node_errors": {"4": {"errors": [{"type": "value_not_in_list", "message": "Value not in list",
                                      "details": "ckpt_name: 'sdxl.safetensors' not in ['other.safetensors']",
                                      "extra_info": {"input_name": "ckpt_name", "received_value": "sdxl.safetensors"}}],
                          "dependent_outputs": ["9"], "class_type": "CheckpointLoaderSimple"}}}


def test_a_missing_model_file_is_named_with_its_node():
    text = rejection_message(json.dumps(MISSING_MODEL))
    assert text.startswith("Workflow rejected: model file missing in ComfyUI: sdxl.safetensors (ckpt_name of node 4 "
                           "CheckpointLoaderSimple)")
    assert "ComfyUI said:" in text and "not in ['other.safetensors']" in text      # the raw answer still follows


def test_a_node_not_installed_is_named():
    for error in ({"type": "invalid_prompt", "message": "Cannot execute because node UNETLoaderGGUF does not exist.",
                   "details": "Node ID '#7'"},
                  {"type": "missing_node_type", "message": "Node 'TextEncodeAceStepAudio' not found."}):
        text = rejection_message(json.dumps({"error": error, "node_errors": {}}))
        assert text.startswith("Workflow rejected: a node of the workflow is not installed in ComfyUI (")
        assert error["message"] in text


def test_another_refusal_or_a_text_that_is_not_json_is_kept_as_it_was():
    other = {"error": {"type": "prompt_outputs_failed_validation", "message": "x"},
             "node_errors": {"3": {"errors": [{"type": "value_smaller_than_min", "extra_info": {"input_name": "steps"}}],
                                   "class_type": "KSampler"}}}
    assert rejection_message(json.dumps(other)) == "Workflow rejected: " + json.dumps(other)
    assert rejection_message("Internal Server Error") == "Workflow rejected: Internal Server Error"
    assert rejection_message('{"node_errors": {"1": {"errors": ["odd"]}}}').startswith("Workflow rejected: {")
