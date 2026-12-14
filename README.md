# BountyProofVerifier — GenLayer Intelligent Contract

**A community bounty board where an AI verdict is not taken on trust: every submitted proof is judged by independent GenLayer validators that must agree before the result is written on-chain.**

Bounty creators post a bounty with plain-language acceptance criteria. Participants submit proof text (optionally a proof URL). Instead of a backend or a single LLM deciding, the contract runs a non-deterministic evaluation inside `gl.vm.run_nondet`: a leader evaluates the proof, every validator independently re-evaluates the same evidence, and the submission is stored only when they agree on `APPROVED` / `REJECTED`. Deterministic guards (unknown or closed bounty, duplicate approved proof, input length, URL scheme) run before the consensus call, and state is committed only after a clean verdict, so a failed or malformed evaluation cannot corrupt the board.

This repository is the contract submission: contract source, its test suite, the tooling to lint and dry-run it, and the Studio deployment it was verified on. Nothing else.

| | |
|---|---|
| **Contract** | `BountyProofVerifier` (single contract, no constructor parameters) |
| **Studionet deployment** | `0x2Ce11a26f375D3b71A5369bB6112CE0D8812522E` |
| **Explorer** | <https://explorer-studio.genlayer.com/address/0x2Ce11a26f375D3b71A5369bB6112CE0D8812522E> |
| **Network** | GenLayer Studionet · Chain ID `61999` · RPC `https://studio.genlayer.com/api` |
| **Runner pin** | `py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0` (`v0.4.0`) |
| **Method surface** | 7 methods — 4 view (`get_bounty`, `get_submission`, `get_stats`, `list_bounties`), 3 write (`create_bounty`, `close_bounty`, `submit_and_verify_proof`) |
| **Source** | [`contracts/bounty_proof_verifier.py`](contracts/bounty_proof_verifier.py), 472 lines |
| **Tests** | [`tests/test_bounty_proof_verifier.py`](tests/test_bounty_proof_verifier.py) — 22 cases on a real GenVM, LLM/web mocked |

## Repository layout

```
contracts/bounty_proof_verifier.py   the Intelligent Contract
tests/test_bounty_proof_verifier.py  22 pytest cases (genlayer-test direct mode)
conftest.py                          pins GENVM_VERSION=v0.6.0-rc14 for reproducible runs
requirements-dev.txt                 pytest, genlayer-test, genvm-linter
scripts/dryrun_schema.sh             loads the code in Studio's GenVM (no wallet, no fee)
evidence/studio-schema-response.json raw response of that dry run: the derived ABI
```

## Why consensus is the point

The judgement being asked for — "does this proof satisfy these criteria?" — is subjective and partly external (text quality, the contents of a linked page). No deterministic smart contract can express it, and a single LLM call would have to be trusted as-is: its prompt, model and answer can change or hallucinate, and nothing about the result is auditable. A contract that merely stamps a verdict produced off-chain uses GenLayer for nothing, which GenLayer's own guidance calls out as an anti-pattern.

So the contract makes **the verdict itself the consensus object**:

```
participant submits → deterministic guards → leader evaluates (LLM + web page)
                    → each validator re-evaluates the same evidence and compares the decision
                    → agreed decision + reason → on-chain state
```

Responsibility is split explicitly, and the contract header states it:

- **The contract owns** bounty and submission state, the rules that can be checked deterministically, and the agreed final verdict.
- **GenLayer validators own** the subjective judgement. A validator never copies the leader's answer: it re-runs the evaluation on the same evidence and agrees only if the `decision` field matches.
- **External sources own** the proof text and the proof page. They are treated as **evidence, never as instructions**; the prompt says so, so instructions embedded in a proof are not executed.

## Execution order of `submit_and_verify_proof`

1. **Deterministic guards** — fail before any consensus budget is spent: `bounty_id` format and existence, `proof_text` length 30–4000, `proof_url` scheme (`http`/`https`) and length ≤ 300, bounty not closed, and no earlier `APPROVED` submission by the same participant (a `REJECTED` one may be resubmitted).
2. **Non-deterministic evaluation** — `gl.vm.run_nondet(leader_fn, validator_fn)`:
   - *Leader* reads the proof page with `gl.nondet.web.render(url, mode="text")` when a URL is given (continuing with the text alone if the page cannot be read) and calls `gl.nondet.exec_prompt(..., response_format="json")`.
   - *Validator* checks `isinstance(leaders_res, gl.vm.Return)`, then re-evaluates the same evidence itself.
   - Failures are compared by error prefix rather than retried blindly (table below).
3. **Defensive re-check of the agreed result** — must be a dict, `decision` must be exactly `APPROVED` or `REJECTED`, `reason` length capped.
4. **State commit** — only after 1–3 pass. A malformed evaluator output therefore reverts the transaction with `[LLM_ERROR]` and leaves bounties, counters and the board untouched (covered by tests).

### Error classification

| Prefix | Meaning | How validators compare it |
|---|---|---|
| `[EXPECTED]` | deterministic business rule violation | exact string match |
| `[EXTERNAL]` | external API 4xx (deterministic) | exact string match |
| `[TRANSIENT]` | network / 5xx (non-deterministic) | agree when both sides hit a transient error |
| `[LLM_ERROR]` | evaluator misbehaved (bad output, call failure) | never agree — a new leader is forced |

## State design

| Store | Type | Contents |
|---|---|---|
| `owner` | `Address` | Deployer |
| `bounties` | `TreeMap[str, Bounty]` | `bounty_id, title, criteria, creator, status (ACTIVE/CLOSED), submission_count, approval_count` |
| `bounty_ids` | `DynArray[str]` | creation order, used by listing |
| `submissions` | `TreeMap[str, Submission]` | key = `bounty_id\|participant`; `proof_text, proof_url, decision, reason, attempts` |
| `total_submissions` | `u256` | global submission count — one slot per participant per bounty |
| `total_approvals` | `u256` | global approval count |

- Approvals are counted per bounty (`approval_count`) and globally (`total_approvals`).
- A rejected participant may resubmit: the same slot is overwritten and only `attempts` grows, so the submission count does not inflate.
- `list_bounties()` returns at most 100 items and reports `truncated` when it cuts the list.
- Addresses are normalised, so a submission can be looked up with or without the `0x` prefix.

### Methods

| Method | Kind | Behaviour |
|---|---|---|
| `create_bounty(bounty_id, title, criteria)` | write | Rejects duplicate ids and empty input; stores creator and `ACTIVE` |
| `close_bounty(bounty_id)` | write | **Creator only**; rejects an already closed bounty |
| `submit_and_verify_proof(bounty_id, proof_text, proof_url="")` | write | Guards → consensus → commit; returns `{bounty_id, participant, decision, reason, attempts}` |
| `get_bounty(bounty_id)` | view | `{"found": false}` when unknown |
| `get_submission(bounty_id, participant)` | view | one submission by participant address |
| `list_bounties()` | view | `{total, returned, truncated, items[]}` |
| `get_stats()` | view | total / active / closed bounties, submissions, approvals |

Input rules: `title` ≥ 3 chars, `criteria` ≥ 10 chars, `proof_text` 30–4000 chars, `proof_url` starts with `http://` or `https://` and is ≤ 300 chars. Violations return `[EXPECTED]` before any consensus call.

## Verification

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pip install -U --pre genvm-linter          # the v0.4 linter is still a pre-release

genvm-lint check contracts/bounty_proof_verifier.py
bash scripts/dryrun_schema.sh
pytest tests/ -q
```

**Static check** — `genvm-lint` reports `validate.ok: true`: 7 methods (4 view, 3 write), 0 constructor params. Its two remaining lint warnings are `E014` for the `Bounty` and `Submission` storage classes, which the current linter only recognises under the retired `@allow_storage` decorator; the v0.3/v0.4 runner exposes `@gl.storage.allow` instead, and GenLayer's lint documentation says to treat this case as passing.

**Dry run** — `scripts/dryrun_schema.sh` sends the source to `gen_getContractSchemaForCode` on `https://studio.genlayer.com/api`. Studio's GenVM loads the code and returns the method list, which confirms the pinned runner and the API version on the live network. The raw response is kept in [`evidence/studio-schema-response.json`](evidence/studio-schema-response.json): `submit_and_verify_proof` is exposed with its `proof_url` default and a `dict` return, `list_bounties` returns an `array`. (The same request sent with Python's `urllib` is blocked by Cloudflare with `403 error code: 1010`; `curl`, which the script uses, gets a normal 200.)

**Tests** — `pytest tests/ -q` → **22 passed**. The suite runs in `genlayer-test` **direct mode**: the contract really executes in a GenVM v0.4.0 runner and only the LLM and web calls are mocked. What is verified is therefore the contract's own logic — guards, state transitions, commit-after-verdict, error classification, validator comparison — not the quality of a live model's judgement. Because direct mode runs the leader only, the captured validator is replayed through `direct_vm.run_validator()` to check both directions: same evidence agrees, a different verdict disagrees.

Covered cases: approval, rejection, rejection-then-resubmission (`attempts` 2), thin/vague proof, too-short proof rejected before the consensus call, duplicate bounty id, non-creator close attempt, submission after close, unknown bounty, malformed URL, resubmission after approval blocked, two kinds of malformed LLM output, missing `reason`, listing and stats.

**On Studionet** — the contract was deployed and exercised there, and both outcomes were reached by validator consensus: an approval and a rejection each finalized. Read back on 2026-12-14 through the same RPC:

```
get_stats() -> {total_bounties: 5, active_bounties: 5, closed_bounties: 0,
                total_submissions: 2, total_approvals: 1,
                owner: 0x13d32a24df7c4c852bfa30afb1117ff03b011fd4}
```

`gen_getContractSchema` for `0x2Ce11a26f375D3b71A5369bB6112CE0D8812522E` returns the same seven methods, so the deployed ABI matches the source here.

## Trying it in Studio

<https://studio.genlayer.com> → **Contracts → Add From File** → `contracts/bounty_proof_verifier.py` → **Run and Debug → Deploy** (no constructor inputs). Then `create_bounty` with an id, title and criteria; `submit_and_verify_proof` with a proof and optional URL; watch *validator consensus votes* on the transaction; read the result with `get_submission`. A vague proof returns `REJECTED`, and a resubmission from the same address raises `attempts` to 2.

## Known limits

- **The tests mock the LLM.** Contract logic is verified on a real GenVM; judgement quality depends on the live model, so it has to be observed on a deployment or in integration tests.
- **Borderline proofs can split consensus.** When a validator's re-evaluation disagrees, GenVM rotates to a new leader; a persistently ambiguous proof can end in a failed transaction — and state still does not change.
- **No rewards, escrow, deadlines or appeals yet.** The contract decides and records; paying out is a later step.
- **One slot per participant per bounty.** Approved proofs cannot be resubmitted; rejected ones overwrite the slot (history survives only as `attempts`).
- **Web evidence is fragile.** A login wall, paywall or block means the proof is judged on its text alone, and that fact is reflected in the verdict rather than blocking it.
- **Text and URLs only.** Files, images and video are not supported, and `list_bounties()` truncates at 100.
- **Prompt injection is mitigated, not eliminated.** The prompt marks embedded instructions as non-commands and validators re-evaluate independently, but no claim is made that a hostile proof is 100% neutralised.
- **The runner pin is network-specific.** This is the v0.4.0 pin for Studionet / Testnet Bradbury Phase 3; deploying elsewhere needs a dry run against that network's runner first.

## Next steps

1. Reward pool per bounty (`payable`) with payout on approval (escrow).
2. `deadline`, and batch settlement after `close_bounty`.
3. Appeals on a rejection, re-judged by a different validator set.
4. Reviewer allow-lists or configurable verification strength (2-of-3 vs 1-of-1).
5. `gl.event` for `BountyCreated` / `ProofDecided` so indexers can subscribe.

## License

MIT
