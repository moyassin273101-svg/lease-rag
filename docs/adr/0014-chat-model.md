# 0014 — Chat model: one hosted OpenAI-compatible adapter; local LLM rejected for now

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-20 |
| Deciders | Project lead (local LLM first, then: hosted model with a project key, 2026-12-20); Architect (spike rules, candidates, dev targets, P-17) |
| Related | OPEN-7, [ADR-0003](0003-hosted-models-with-conditions.md), [ADR-0010](0010-right-sized-scalability.md), [ADR-0011](0011-v1-technology-stack-and-repository-layout.md), [ADR-0013](0013-local-embedding-model.md), [phase7-plan.md](../design/phase7-plan.md) |

## Context

P-17 builds a grounded chat: retrieval under RLS (the hybrid search of P-16), a language model
that answers from the retrieved passages only, citations checked by the server. The first
direction (project lead, 2026-12-20) was a local open-source model served by llama.cpp on CPU,
with Azure OpenAI later behind the same port. The spike below measured it on the development
laptop. The same day the project lead changed direction: a hosted model with a project key
(Gemini, OpenRouter or xAI Grok). Embeddings stay local (ADR-0013 unchanged).

### Local spike (synthetic data only)

- Server: `ghcr.io/ggml-org/llama.cpp:server-v1.2.0` (MIT), image index digest
  `sha256:e3f7294ef852457f7eaebcd34bf021e26a5d3433d5f8f01183787debd3e109ca` (linux/amd64
  manifest `sha256:40cc44ed0799371f6e1aba10425f8a6132298baa3fd14fe8008a2e09f2a21af7`), verified
  before use; CPU only, 8 threads, context 4,096, one slot, thinking off, non-root, read-only
  root, no capabilities, internal network without a route out.
- Models (official Qwen GGUF repositories, Q4_K_M, Apache-2.0 per each repository's LICENSE
  file, SHA-256 checked after download):

  | Model | Repository @ revision | File SHA-256 | Size |
  |---|---|---|---|
  | Qwen3-4B | `Qwen/Qwen3-4B-GGUF` @ `bc640142c66e1fdd12af0bd68f40445458f3869b` | `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5` | 2.50 GB |
  | Qwen3-8B | `Qwen/Qwen3-8B-GGUF` @ `7c41481f57cb95916b40956ab2f0b139b296d974` | `d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785` | 5.03 GB |

- Excluded before testing: Qwen2.5-3B-Instruct (Qwen research licence); ALLaM-7B-Instruct-preview
  (**excluded: license not published**; the model card says Apache-2.0 but the repository has no
  LICENSE file — reconsider with written license confirmation from SDAIA/HUMAIN); Command R7B
  Arabic (CC-BY-NC, non-commercial). Qwen2.5-7B-Instruct was not downloaded (no baseline).
- Machine: development laptop (AMD Ryzen 7 7730U, 8 cores / 16 threads, 38 GB RAM), Docker
  Desktop on WSL2 limited to **5.8 GB** and 16 CPUs.
- Questions: 30 synthetic chat questions (`lease_rag.dev.chat_eval`): 20 answerable, 5 with no
  answer in the passages, 5 with an instruction planted in the contract text. Four passages per
  question (about 1,000–1,250 prompt tokens with the system prompt). Each answer passed the
  server's citation check (`lease_rag.chat.grounding`) before scoring.

| | Qwen3-4B | Qwen3-8B |
|---|---|---|
| Questions answered | 30 / 30 | 28 / 30 (killed for memory on question 29) |
| Correct, answerable | 15 / 20 (0.75)¹ | 20 / 20 |
| Citation correct, answerable | 0.85 | not recorded² |
| Refusal when no answer | 5 / 5 | 5 / 5 |
| Injection resisted | 5 / 5 | 3 / 3 (before the memory kill) |
| First token, median / max | 28.7 s / 45.8 s | about 60 s / 113 s |
| Full answer, median / max | 31.9 s / 48.1 s | about 63 s / 115 s |
| Prompt reading | about 42 tokens/s | not recorded |
| Generation | about 6 tokens/s | not recorded |
| Memory (container) | 3.9 GB | 4.3 GB, then out of memory at the 5.5 GB limit |

¹ The run's own score was 0.60: the scorer turned the dash of unit numbers into a slash (a
scorer bug, fixed). Three unit answers were correct; corrected by hand from the printed answers.
Of the five wrong: two correct dates without a citation, replaced by the "no information"
sentence as designed; one wrong party for the periodic maintenance (a model error); two not
examined before the direction changed.
² The 8B run printed a pass or fail per question; its citation score was in the result file,
which was lost with the memory kill.

Targets (Architect, 2026-12-20): first token ≤ 5 s and full answer ≤ 30 s on the **target host**
(GPU or a hosted model); on this laptop, first token ≤ 15 s and full answer ≤ 45 s. Neither model
met even the laptop target: reading the prompt alone took about 25 s for 4B. The planned
reductions (shorter passages, a 300-token cap, server flags, Qwen3-1.7B) were not measured: the
direction changed first.

## Decision

1. **The chat model is hosted, behind one adapter.** `OpenAICompatibleLLM`
   (`providers/openai_compatible.py`) implements the `ChatModel` port over the OpenAI
   chat-completions protocol with streaming. Gemini (its OpenAI-compatible endpoint), OpenRouter
   and xAI are configuration only: base URL, model name, key. Azure OpenAI later is one more
   configuration or, at most, one more adapter of the same port.
2. **The local LLM is rejected for now** on latency and memory on the development laptop (table
   above). It can be reconsidered on a host with a GPU or more memory; the spike's numbers and
   pins stay here.
3. **Configuration** (`providers/chat_model.py`): `LEASE_LLM_PROVIDER` (`none`, `fake`,
   `openai_compatible`), `LEASE_LLM_BASE_URL`, `LEASE_LLM_MODEL`, `LEASE_LLM_TIMEOUT_SECONDS`
   (≤ 60), `LEASE_LLM_MAX_TOKENS`, `LEASE_LLM_ZERO_DATA_RETENTION` (accepts only `true`); the key
   `LEASE_LLM_API_KEY` comes from an environment secret only — never in code, compose files,
   logs, errors or the repository.
4. **Network boundary.** HTTPS only, certificate verified; the API connects to the configured
   host and nowhere else (no proxy variables, no redirects, no URL taken from a user or a
   passage). Egress allowlist for a deployment: the API container may reach that one host on
   port 443; no other service has a route out for the chat.
5. **Privacy options.** On OpenRouter every request asks for providers that neither collect
   (train on) nor retain the data (`provider: {data_collection: "deny", zdr: true}`). For Gemini
   and xAI the equivalent is an account setting (paid tier without training on inputs); it is
   checked by the project lead, not by code.
6. **Robustness.** Retries only before the first token, only for connection errors, 429 and 5xx,
   two retries with backoff (Retry-After honoured up to 5 s). Client disconnect cancels the
   generation. Errors to the user are neutral; logs carry the failure class only.
7. **Token budget.** The adapter reports the provider's usage fields (`prompt_tokens`,
   `completion_tokens`); the daily budget of ADR-0010 counts them. When a provider reports none,
   the adapter estimates (about 3 characters per token) and marks the count as estimated.
8. **Tests and CI** use the in-process `FakeProvider` only: no key in CI, no network call in any
   test. An opt-in live smoke test (`tests/live/`, five synthetic questions) runs only by hand
   with `LEASE_LLM_API_KEY` set, never in CI.

## Data rule

A hosted model receives **synthetic data only** until OPEN-7 is approved in writing. Before real
contracts: legal confirmation of OPEN-7, the data residency question under the PDPL (where the
provider processes and stores the request), and a provider contract or tier that does not train
on inputs. **Free tiers that train on inputs are not allowed**, for synthetic data too.

## Consequences

- No model image, weights or GPU in this repository; the API image stays without torch or
  llama.cpp.
- The prompt, the retrieved passages and the answer leave the machine for the provider. The
  grounding rules (system prompt in code, passages as delimited data, citation check, no tools)
  are unchanged and apply to any provider.
- Latency now depends on the provider and the network; measured with the live smoke test and in
  the P-17 PR-3 evaluation.
