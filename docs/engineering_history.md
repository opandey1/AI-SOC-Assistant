# Engineering History

Eight problems the project ran into early on, and how each was fixed. They were kept in the
README until 19 December 2026; the [status record](project_status.md) has the later work.

## 1. Feature Engineering: Robust Categorical Encoding

**Initial state:** The pipeline used `LabelEncoder` for categorical network features such as protocol, service, and flag.

**Challenge:** `LabelEncoder` creates false mathematical ordinals and can crash when live traffic introduces a category not seen during training.

**Fix:** The preprocessing pipeline uses `OneHotEncoder(handle_unknown="ignore")`. Class balancing uses deterministic random oversampling of exact training rows, avoiding fractional categorical, binary, and integer telemetry values.

**Win:** The feature representation is resilient to novel service values, and balancing preserves valid telemetry domains without synthesizing impossible records.

## 2. Agent Orchestration: Migrating to LangGraph

**Initial state:** The assistant logic relied on older LangChain agent patterns.

**Challenge:** Modern tool-calling workflows benefit from clearer state handling and more reliable agent execution.

**Fix:** The agent layer uses `langchain.agents.create_agent` on the pinned LangGraph 1.x release and passes the system prompt as `system_prompt=`. It replaced LangGraph's `create_react_agent`, which 1.x deprecated (and which took `prompt=`; earlier releases used `state_modifier`).

**Win:** The orchestration layer is more maintainable and better aligned with current LangChain/LangGraph patterns.

## 3. Environment Constraints: Offline and Local LLM Execution

**Initial state:** LLM usage was tied to cloud provider calls.

**Challenge:** SOC environments often restrict transmission of raw telemetry, internal IPs, and security logs to external APIs.

**Fix:** `initialize_llm` supports Ollama, OpenAI and Anthropic. The template provider never reaches it: `generate_incident_ticket` returns the deterministic ticket before any model is built (`src/agent.py`, `generate_incident_ticket`). The `--no-llm` path therefore performs no model or threat-intelligence network calls, and external lookups require an explicit `SOC_ENABLE_THREAT_INTEL=true` opt-in.

**Win:** Template mode can run with networking disabled, while Ollama provides a local-model option for privacy-sensitive demos and restricted environments.

## 4. Threat Intel Integration: Fault-Tolerant API Tools

**Initial state:** Threat-intelligence tools were placeholders.

**Challenge:** Real APIs can fail, rate-limit, or return verbose nested payloads that overwhelm the LLM context.

**Fix:** AbuseIPDB and NVD lookups are disabled by default. When explicitly enabled, they use timeouts, input validation, explicit error handling, and compact response formatting.

**Win:** API failures become ticket context instead of Python process failures.

## 5. Explainable AI: Cross-Version SHAP Compatibility

**Initial state:** SHAP extraction assumed one output shape.

**Challenge:** SHAP has changed multi-class output formats across versions.

**Fix:** The explanation layer handles both legacy list outputs and newer 3D array outputs, maps class labels through the model's class ordering, and resolves evidence by feature name.

**Win:** The code is more portable across dependency versions.

## 6. Forensic Accuracy: Real-World Metrics

**Initial state:** The explanation bundle risked exposing scaled z-score values to the LLM.

**Challenge:** SOC analysts need real packet, byte, count, and rate values, not normalized model inputs.

**Fix:** Model inference still uses scaled values, while SHAP evidence includes the unscaled processed feature values.

**Win:** Generated tickets read like analyst evidence rather than model internals.

## 7. GenAI Guardrails: Constraining LLM Output and Reducing Hallucination Risk

**Initial state:** Smaller local models could drift into code snippets or raw floating-point SHAP values.

**Challenge:** The assistant must produce a tight incident ticket, not a generic explanation or script.

**Fix:** The system prompt enforces ticket-only output, while response validation rejects malformed sections, invalid SPL blocks, and raw SHAP leakage. Invalid provider output falls back to the deterministic renderer.

**Win:** The GenAI layer translates model evidence into actionable SOC workflow output.

## 8. Anomaly Scoring: Stable Calibration and Verdicts

**Initial state:** Isolation Forest risk was normalized against each test batch, and single-record ticketing used a different raw-score rule.

**Challenge:** The same connection could receive a different anomaly verdict depending on unrelated rows in the batch.

**Fix:** Calibration bounds are learned from training-normal traffic and reused for both batch scoring and single-connection ticketing. One threshold now drives the fused verdict everywhere.

**Win:** Alert selection, explanations, and generated tickets agree on why a connection was flagged.
