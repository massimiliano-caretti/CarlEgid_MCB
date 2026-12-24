# Dependency map of the engine

Generated from the code by `python scripts/dev/dependency_map.py`; never edit it by hand (tests/tooling/test_dependency_map.py
fails when it is stale). Run-time imports only, the graph import-linter checks. *Layer*: the rank in the
layers contract of `.importlinter` (0 = top; a subsystem outside the contract has none). An import marked
↑ goes up a layer: each is one of the contract's listed exceptions. The numbers count module-to-module
imports.

## Subsystems

| Subsystem | Layer | Modules | Imports (subsystem, imports) | Imported by |
|---|---|---|---|---|
| launch | — | 1 | app 1 | 0 |
| main | — | 1 | app 1 | 0 |
| agents | 0 | 497 | core 422, coding 234, llm 138, tools 136, security 65, assistant 61, memory 44, storage 44, domains 29, integrations 12, knowledge 11, sandbox 11, formats 8, maintenance 4 | 11 |
| api | 0 | 291 | core 410, security 137, assistant 114, agents 108, integrations 90, llm 74, tools 58, formats 52, memory 51, domains 39, coding 33, storage 31, maintenance 21, app 19, sandbox 14, knowledge 8 | 3 |
| app | 0 | 19 | core 47, integrations 31, llm 22, agents 21, assistant 20, storage 14, memory 13, security 11, domains 10, api 8, coding 8, sandbox 6, maintenance 5, formats 3, tools 3, knowledge 2 | 5 |
| assistant | 0 | 332 | core 226, tools 43, agents 25, storage 25, memory 21, formats 17, llm 17, domains 13, security 13, integrations 8, coding 7, sandbox 5, api 1, knowledge 1 | 11 |
| coding | 0 | 408 | core 202, agents 79, sandbox 42, tools 35, llm 30, domains 14, security 8, storage 8, integrations 6, memory 4, formats 3, assistant 1, maintenance 1 | 12 |
| domains | 0 | 1231 | tools 697, core 456, formats 272, coding 46, storage 37, security 31, agents 26, llm 26, sandbox 26, integrations 24, assistant 11, knowledge 8, memory 2 | 10 |
| formats | 0 | 490 | core 31, domains 15, storage 10, knowledge 4, sandbox 4, security 4, assistant 2, integrations 1, llm 1, tools 1 | 10 |
| integrations | 0 | 225 | core 226, security 44, assistant 27, tools 27, coding 26, agents 25, storage 21, domains 10, sandbox 9, memory 8, formats 7, knowledge 3, llm 3, app 1 | 11 |
| knowledge | 0 | 52 | core 35, formats 28, llm 11, coding 6, agents 3, security 3, tools 3, sandbox 2, storage 2 | 9 |
| maintenance | 0 | 55 | core 80, llm 20, storage 18, app 8, coding 6, domains 6, sandbox 6, tools 6, memory 4, security 4, api 3, formats 3, integrations 2, knowledge 2, agents 1, assistant 1 | 5 |
| memory | 0 | 100 | core 89, llm 31, storage 16, agents 12, security 9, coding 8, assistant 5, tools 2, integrations 1 | 10 |
| security | 0 | 87 | core 82, tools 10, storage 8, sandbox 7, coding 6, integrations 4, agents 3, domains 2, maintenance 2, memory 2, assistant 1 | 13 |
| tools | 0 | 362 | core 400, formats 276, coding 196, assistant 75, security 69, integrations 63, agents 57, sandbox 42, storage 39, domains 19, llm 17, memory 16, knowledge 13 | 12 |
| llm | 1 | 225 | core 132 | 12 |
| sandbox | 1 | 73 | core 29, security 2 ↑, storage 2 | 12 |
| storage | 2 | 52 | core 38 | 14 |
| core | 3 | 109 | coding 1 ↑ | 16 |

## launch

| Part | Imports |
|---|---|
| (package) | app 1 |

## main

| Part | Imports |
|---|---|
| (package) | app 1 |

## agents

| Part | Imports |
|---|---|
| away | core 5, tools 1 |
| chat | core 74, coding 46, llm 37, assistant 28, tools 28, memory 19, storage 16, security 9, knowledge 7, integrations 6, domains 4, sandbox 1 |
| custom | core 9, coding 3, domains 3, memory 3, storage 2, integrations 1, llm 1, sandbox 1, tools 1 |
| delegation | core 22, coding 7, tools 6, domains 5, llm 5, sandbox 5, storage 2, integrations 1 |
| intent | core 9, storage 4, memory 3, coding 2, llm 2 |
| lab | core 11, llm 1 |
| loop | core 100, tools 68, coding 56, llm 37, security 36, assistant 29, domains 10, memory 10, storage 10, formats 3, maintenance 2, knowledge 1, sandbox 1 |
| modes | coding 17, core 11, tools 2, llm 1, memory 1, storage 1 |
| projects | coding 12, core 7, integrations 1, sandbox 1, security 1, tools 1 |
| prompts | core 7, memory 3, llm 2, coding 1, storage 1 |
| reasoning | core 3, coding 2, llm 2, domains 1, security 1 |
| recipes | core 9, security 3, coding 1, llm 1, maintenance 1, tools 1 |
| replay | core 8, security 1 |
| review | coding 22, core 22, formats 3, knowledge 2, tools 2, assistant 1, integrations 1, llm 1, memory 1, storage 1 |
| roles | coding 5, domains 1, tools 1 |
| runs | core 37, coding 10, llm 9, storage 5, tools 2, assistant 1, security 1 |
| specialists | core 28, coding 24, tools 15, llm 6, domains 4, security 3, assistant 1, integrations 1, knowledge 1, sandbox 1, storage 1 |
| strategy | core 37, coding 21, llm 21, security 7, formats 2, maintenance 1 |
| tool_choice | core 9, llm 9, tools 6, coding 3, security 3, integrations 1, memory 1, sandbox 1 |
| virtual_context | core 9, llm 3, memory 3, assistant 1, coding 1, domains 1, storage 1 |
| workflows | core 5, tools 2, coding 1 |

## api

| Part | Imports |
|---|---|
| chat_deletion | storage 4, agents 3, core 3, coding 2, assistant 1, domains 1, integrations 1, sandbox 1 |
| chat_export | core 3, storage 3, formats 1 |
| chat_export_pdf | assistant 2, core 2, tools 2 |
| coding_model_proposal | core 2, llm 2 |
| compat | core 53, llm 19, domains 9, agents 8, tools 8, security 6, storage 6, integrations 4, assistant 1, sandbox 1 |
| dependencies | core 3, agents 1, app 1, integrations 1, security 1 |
| errors | core 1 |
| media_studio | core 8, tools 4, integrations 2, agents 1, domains 1, security 1, storage 1 |
| models_engines | llm 4, assistant 3, core 3, integrations 2, tools 2, knowledge 1 |
| network_gate | security 1 |
| network_limits | core 1, security 1 |
| replay_judge | core 1, domains 1 |
| routes | core 330, security 127, assistant 107, agents 95, integrations 80, formats 51, memory 51, llm 49, tools 42, coding 31, domains 27, maintenance 21, app 18, storage 17, sandbox 12, knowledge 7 |

## app

| Part | Imports |
|---|---|
| container | integrations 20, llm 14, assistant 12, storage 12, agents 11, core 10, memory 10, security 8, coding 6, maintenance 3, tools 3, domains 2, formats 2, knowledge 1, sandbox 1 |
| document_sources | integrations 1, knowledge 1 |
| features | core 2 |
| idle_restart | core 2 |
| launch | core 2, security 1 |
| main | core 13, api 8, integrations 8, agents 5, assistant 5, llm 4, domains 3, memory 2, security 2, storage 2, coding 1, formats 1, maintenance 1, sandbox 1 |
| readiness | core 2, integrations 1 |
| release | core 3, assistant 1, coding 1, domains 1, llm 1, sandbox 1 |
| run_marker | core 1 |
| turn_warm_up | agents 2, core 2, domains 1 |
| update_apply | core 3 |
| updates | core 4 |
| warm_up | agents 3, core 3, domains 3, llm 3, sandbox 3, assistant 2, integrations 1, maintenance 1, memory 1 |

## assistant

| Part | Imports |
|---|---|
| artifacts | core 129, tools 24, formats 14, storage 14, sandbox 5, security 5, agents 2, integrations 2, api 1 |
| corrections | core 2, agents 1 |
| interface_mods | core 2, storage 1 |
| language | domains 4, agents 2, core 2, memory 1 |
| llm_wiki | tools 6, core 2, agents 1, security 1 |
| media_player | core 3 |
| memory_map | memory 11, core 1 |
| personal | core 5, memory 3, storage 1 |
| scheduler | core 35, agents 9, llm 7, security 6, tools 6, coding 5, integrations 5, storage 4, memory 2, knowledge 1 |
| speech | core 26, domains 8, llm 7, tools 7, formats 3, storage 3, agents 1, coding 1, integrations 1 |
| style | core 17, agents 9, memory 4, coding 1, domains 1 |
| team_channels | core 2, security 1, storage 1 |
| vision_service | llm 3, storage 1 |

## coding

| Part | Imports |
|---|---|
| analysis | core 27, agents 22 |
| approvals | core 3, integrations 2, assistant 1, maintenance 1, tools 1 |
| assist | core 12, agents 8, llm 8, sandbox 5, tools 2 |
| batch | llm 2 |
| blueprint | core 5 |
| harnesses | core 4 |
| knowledge | core 11, memory 3, agents 1, llm 1, tools 1 |
| language_packs | domains 6, core 5, formats 3, agents 1, tools 1 |
| lsp | core 7, domains 1 |
| python_pack | domains 3, core 2 |
| remote | core 9, tools 6, sandbox 4, security 2 |
| repo_index | core 4, storage 3, sandbox 2, agents 1, llm 1 |
| run_merge | core 4, sandbox 2 |
| runtime_trace | agents 1, core 1, sandbox 1, tools 1 |
| strategies | agents 25, core 23, llm 14, tools 6, integrations 3, sandbox 3, security 1 |
| turn | core 9, agents 2, storage 1 |
| verification | core 29, sandbox 15, agents 14, tools 9, domains 4, llm 4, security 2 |
| workspace | core 47, sandbox 10, tools 8, agents 4, storage 4, security 3, integrations 1, memory 1 |

## domains

| Part | Imports |
|---|---|
| arts | tools 107, formats 91, core 22, coding 6, integrations 2, security 2, storage 2, assistant 1, knowledge 1 |
| computing | core 38, tools 22, coding 10, security 10, sandbox 2, storage 2 |
| engineering | tools 126, core 76, formats 54, coding 10, storage 5, sandbox 4, security 3, integrations 1 |
| everyday | tools 145, core 120, formats 52, storage 13, integrations 8, assistant 4, coding 3, security 2, memory 1, sandbox 1 |
| framework | agents 20, core 18, tools 7, llm 2, coding 1, memory 1, storage 1 |
| humanities | tools 98, core 51, formats 33, coding 6, assistant 4, storage 4, security 3, integrations 2, knowledge 2, sandbox 2, llm 1 |
| professional | tools 20, core 11, formats 11, coding 2, knowledge 2, security 2, agents 1 |
| science | tools 172, core 120, formats 31, llm 23, sandbox 17, integrations 11, storage 10, security 9, coding 8, agents 5, knowledge 3, assistant 2 |

## formats

| Part | Imports |
|---|---|
| audio | core 3 |
| cad | tools 1 |
| chat_export | core 3, assistant 2, storage 2 |
| common | core 3, sandbox 1 |
| diagrams | core 2, storage 1 |
| document_edit | storage 1 |
| finance | knowledge 1, security 1 |
| fritzing | security 1 |
| geodata | storage 1 |
| graphics | core 2, integrations 1 |
| health | core 2, domains 1, security 1 |
| legal_documents | storage 1 |
| medical_imaging | core 3, storage 1 |
| mesh3d | core 1, storage 1 |
| midi | core 2 |
| notation | core 2 |
| pdf_ops | core 1 |
| photos | core 1, llm 1 |
| pim | knowledge 2 |
| scene3d | core 3, sandbox 3, storage 1 |
| scientific_files | domains 14, core 1, storage 1 |
| signatures | core 1, knowledge 1, security 1 |
| tabular | core 1 |

## integrations

| Part | Imports |
|---|---|
| agent_bridge | core 1, domains 1 |
| assets3d | core 4, formats 2, tools 2 |
| avatar_instance | core 3, storage 1 |
| avatar_photo | core 1 |
| browser | core 7, security 2, agents 1, storage 1, tools 1 |
| browser_extension | core 3, agents 1, coding 1, security 1, storage 1 |
| browsing_memory | core 2, knowledge 1, storage 1 |
| channels | core 54, security 19, assistant 16, tools 6, agents 5, storage 3, domains 1 |
| client_check | core 1 |
| client_configs | core 1 |
| comfyui | core 13, storage 3 |
| connectors | core 9, security 4, tools 3, formats 2, knowledge 2, coding 1 |
| earth_live | core 1 |
| editor_next_edit | coding 1, sandbox 1 |
| editor_prewarm | llm 2, app 1 |
| editor_review | core 7, agents 1 |
| external_import | core 11, coding 1, domains 1, memory 1, security 1, storage 1 |
| file_mentions | coding 1, tools 1 |
| forge | core 15, coding 12, assistant 4, sandbox 4, memory 2, security 2, agents 1 |
| games | core 2, llm 1, sandbox 1, tools 1 |
| mcp_agents | agents 7, core 2, domains 2, tools 2 |
| mcp_authorization | core 2 |
| mcp_bridge | core 2 |
| mcp_catalog | core 2, security 1 |
| mcp_chat | core 2 |
| mcp_client_era | core 1 |
| mcp_client_features | core 1 |
| mcp_descriptors | tools 2 |
| mcp_http | core 1, security 1 |
| mcp_install | core 4 |
| mcp_isolation | core 2, sandbox 2 |
| mcp_notebooks | assistant 6, tools 2, core 1, formats 1, security 1 |
| mcp_oauth | core 4, security 1 |
| mcp_on_demand | core 2 |
| mcp_pinning | core 2, security 1 |
| mcp_project | core 2 |
| mcp_project_file | core 1 |
| mcp_prompts | agents 1, core 1 |
| mcp_provenance | core 1 |
| mcp_registry | core 2 |
| mcp_remote_tool | core 3, security 2, tools 2 |
| mcp_resources | core 2, domains 2 |
| mcp_sandbox | sandbox 1 |
| mcp_server | core 5, agents 4, tools 3, coding 2, assistant 1 |
| mcp_web | core 3 |
| mcp_web_servers | core 1 |
| openai_api_key | core 2 |
| package_catalog | core 3, security 1 |
| packages | core 10, coding 6, agents 2, security 2, storage 2, memory 1 |
| plugins | storage 5, agents 2, core 1, memory 1, security 1 |
| push_notifications | core 4, security 1, storage 1 |
| remote_access | core 5, memory 1 |
| science_databases | core 3, tools 2, formats 1, storage 1 |
| skill_catalog | core 3, memory 2 |
| vscode_extension | core 1, security 1 |
| weather | domains 3, core 1, formats 1 |
| webhooks | core 7, security 2, coding 1, storage 1 |
| webpush_lite | core 2 |

## knowledge

| Part | Imports |
|---|---|
| claim_nli | core 2 |
| connector_source | core 1 |
| evidence | core 1 |
| granite_docling | core 2, llm 2 |
| grounding | core 3, agents 2, security 1 |
| index_build | core 4, coding 2, tools 1 |
| index_collection_groups | core 2 |
| index_collections | core 2 |
| index_connectors | core 2 |
| index_model | coding 1, core 1 |
| index_search | core 1 |
| index_sources | core 2 |
| knowledge_index | core 2, llm 2, storage 2 |
| loaders | formats 28, core 2, sandbox 2, tools 1 |
| mail_source | security 2, core 1 |
| ocr | core 2, tools 1 |
| reranker | llm 1 |
| reranker_server | llm 6, core 2 |
| retrieval | agents 1, coding 1 |
| share_check | coding 1 |
| text_chunker | coding 1 |
| vector_stores | core 3 |

## maintenance

| Part | Imports |
|---|---|
| audit_chain | core 1 |
| audit_checkpoint | core 2 |
| audit_log | core 2, coding 1, storage 1 |
| audit_query | storage 1 |
| backup_manager | core 5, storage 1 |
| backup_manifest | core 2 |
| backup_scrub | storage 2 |
| cache_cleanup | core 4 |
| doctor | core 6, coding 4, tools 3, formats 2, llm 2, api 1, integrations 1, knowledge 1, sandbox 1 |
| doctor_blockers | core 4, app 3, llm 1, security 1 |
| doctor_capabilities | core 5, llm 3, tools 3, domains 2, security 2, formats 1, integrations 1 |
| doctor_container | core 1, sandbox 1 |
| doctor_evidence | core 1 |
| doctor_finetuning | core 4, domains 2 |
| doctor_legacy_data | core 3 |
| doctor_remote | core 3 |
| doctor_security | core 2 |
| embedding_migration | core 3, memory 3, knowledge 1, storage 1 |
| engine_probes | core 1, llm 1 |
| evaluation | core 2, domains 2 |
| live_checks | core 3 |
| live_metrics | llm 2 |
| live_monitor | llm 2, agents 1, coding 1, core 1, sandbox 1 |
| machine_sample | llm 4, core 1 |
| media_migration | storage 8, core 6 |
| metrics_export | core 1, llm 1 |
| plan_memories | app 1, assistant 1, memory 1 |
| private_files | core 1 |
| restore_journal | core 1 |
| security_status | core 3, sandbox 3, app 2, security 1 |
| setup_check | core 7, llm 4, api 1, app 1 |
| strata_metrics | core 1 |
| temporary_cleanup | storage 3, core 2, api 1, app 1 |
| usage_stats | core 2, storage 1 |

## memory

| Part | Imports |
|---|---|
| agent_skills | coding 1, core 1, llm 1, security 1, storage 1 |
| answer_names | agents 1, core 1 |
| builtin_skills | core 1, llm 1 |
| chat_archive | core 1, llm 1 |
| chat_topics | llm 2, core 1, storage 1 |
| conversation_recall | core 2, llm 2, storage 1 |
| correction_learner | core 7, agents 2, assistant 1, coding 1, llm 1, storage 1 |
| exchange_vectors | storage 1 |
| feedback_learner | core 1 |
| investigations | agents 1, core 1, storage 1 |
| label_meanings | assistant 1 |
| learning_proposals | core 2, agents 1 |
| long_term_memory | core 4, llm 4, storage 3 |
| memory_dates | core 1 |
| memory_extractor | llm 2 |
| memory_origin | security 2, agents 1 |
| person_memories | core 1 |
| photo_memories | core 2, storage 2 |
| proposals | core 3 |
| reference_checks | core 6 |
| rule_hooks | core 5, security 3, coding 2, agents 1 |
| self_statements | core 1 |
| shared_labels | core 2, assistant 1 |
| short_term_memory | llm 6, core 1, storage 1 |
| skill_editor | core 11, llm 2, security 2, coding 1 |
| skill_evals | core 7, llm 3, agents 2, integrations 1, tools 1 |
| skill_library | llm 2, core 1, storage 1 |
| skill_spec | core 1, llm 1, security 1 |
| upcoming | core 3, assistant 1 |
| user_actions | core 16, llm 3, assistant 1, storage 1 |
| user_instructions | coding 1, core 1, tools 1 |
| vector_cache | storage 1 |
| where_now | core 1 |
| workflow_recording | core 3 |
| working_memory | agents 3, coding 2, core 1, storage 1 |

## security

| Part | Imports |
|---|---|
| auth | core 39, storage 5, integrations 4, agents 3, domains 2, maintenance 2, assistant 1, memory 1 |
| guards | core 23, sandbox 4, storage 3, tools 2, coding 1 |
| permissions | core 16, tools 8, coding 4, sandbox 3, memory 1 |
| privacy | core 4, coding 1 |

## tools

| Part | Imports |
|---|---|
| artifacts | assistant 47, core 9, storage 3, coding 2, security 2 |
| code | coding 120, core 64, sandbox 22, security 21, formats 7, agents 5, domains 5, storage 3, integrations 2 |
| desktop | core 48, security 7, integrations 4, llm 2, storage 2, agents 1, memory 1 |
| files | core 43, coding 37, formats 29, security 6, knowledge 4, sandbox 4, agents 2, storage 2, llm 1 |
| formats | formats 83, core 40, coding 11, security 8, storage 3 |
| framework | core 9, storage 4, formats 3, security 3, coding 2, assistant 1, llm 1, sandbox 1 |
| git | integrations 20, core 15, sandbox 4, coding 3, security 2 |
| media | formats 154, core 92, assistant 21, storage 17, coding 14, integrations 10, llm 8, security 8, sandbox 7, agents 3, domains 2, knowledge 2 |
| orchestration | agents 32, core 17, coding 5, domains 5, integrations 3, security 2, memory 1, sandbox 1, storage 1 |
| personal | core 28, memory 14, agents 12, knowledge 7, assistant 6, security 3, coding 2 |
| web | core 35, integrations 24, domains 7, security 7, llm 5, storage 4, sandbox 3, agents 2 |

## llm

| Part | Imports |
|---|---|
| activation_steering | core 10 |
| backends | core 25 |
| catalogue | core 26 |
| context | core 4 |
| engines | core 26 |
| loaders | core 9 |
| model_arena | core 3 |
| residency | core 25 |
| speeds | core 2 |
| training | core 2 |

## sandbox

| Part | Imports |
|---|---|
| core | core 16, security 2 ↑, storage 2 |
| environments | core 5 |
| network | core 5 |
| session | core 3 |

## storage

| Part | Imports |
|---|---|
| camera_frames | core 2 |
| conversation_export | core 1 |
| conversation_import | core 1 |
| conversation_store | core 2 |
| database | core 1 |
| file_store | core 2 |
| fork_files | core 2 |
| media_accounts | core 1 |
| media_home | core 2 |
| media_moves | core 1 |
| media_owner | core 1 |
| media_places | core 1 |
| person_split | core 1 |
| plugins | core 3 |
| project_store | core 2 |
| share_store | core 1 |
| task_store_files | core 1 |
| temporary_chat | core 8 |
| trash | core 3 |
| user_appearance | core 2 |

## core

| Part | Imports |
|---|---|
| log_context | coding 1 ↑ |
