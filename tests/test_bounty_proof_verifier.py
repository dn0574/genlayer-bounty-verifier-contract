"""Unit tests for the BountyProofVerifier GenLayer contract.

These tests run in `genlayer-test` DIRECT mode: the contract is loaded into a
real GenVM (v0.4.0 runner, the same runner Studio and Testnet Bradbury ship),
but the LLM and web calls are MOCKED. So they verify the contract's own logic —
guards, state transitions, commit-after-verdict behaviour, error classification
and validator comparison — not the quality of a live model's judgement.
Consensus across independent validators is only partially exercised: direct
mode runs the leader and lets us replay the captured validator
(`direct_vm.run_validator()`); full multi-validator consensus needs a Studio
deployment or integration tests.

Run with:
    GENVM_VERSION=v0.6.0-rc14 pytest tests/ -v
"""

import json

import pytest

CONTRACT_PATH = "contracts/bounty_proof_verifier.py"
PROMPT_MARKER = "INDEPENDENT bounty proof verifier"

BOUNTY_ID = "translate-guide-ko"
TITLE = "Korean translation of the GenLayer beginner guide"
CRITERIA = (
    "Publish a public Korean translation of the full GenLayer beginner guide "
    "(all 12 sections) on a public blog and share a link anyone can open."
)

GOOD_PROOF = (
    "I translated all 12 sections of the GenLayer beginner guide into Korean and published "
    "the full post publicly on my blog. The post is 4,100 words, keeps every original "
    "heading, and includes screenshots of the sample contract I deployed on Studio."
)

VAGUE_PROOF = (
    "I worked on the bounty and I think the result is good. People in the community said it "
    "was nice, so it should satisfy all of the requirements written above."
)

MENTION_ONLY_PROOF = (
    "I shared the guide with my friends and they were all interested in GenLayer after "
    "reading it. I can send the messages if the team needs proof of that."
)


def llm_text(text: str) -> str:
    """genlayer-test 0.30 json.loads() every mock string before handing it over,
    so the text the model "returned" has to be double-encoded."""
    return json.dumps(text)


def llm_json(obj) -> str:
    return llm_text(json.dumps(obj))


def approve(reason: str = "All 12 sections are translated and the post is public.") -> str:
    return llm_json({"decision": "APPROVED", "confidence": 92, "reason": reason})


def reject(reason: str = "The link is not public and no section count is shown.") -> str:
    return llm_json({"decision": "REJECTED", "confidence": 80, "reason": reason})


@pytest.fixture()
def contract(direct_vm, direct_deploy, direct_alice):
    """Deployed contract with one active bounty created by alice."""
    instance = direct_deploy(CONTRACT_PATH)
    direct_vm.sender = direct_alice
    instance.create_bounty(BOUNTY_ID, TITLE, CRITERIA)
    return instance


# --------------------------------------------------------------------------- #
# Bounty creation and closing
# --------------------------------------------------------------------------- #
def test_create_bounty_and_read_it_back(contract, direct_alice):
    bounty = contract.get_bounty(BOUNTY_ID)

    assert bounty["found"] is True
    assert bounty["title"] == TITLE
    assert bounty["criteria"] == CRITERIA
    assert bounty["status"] == "ACTIVE"
    assert bounty["submission_count"] == 0
    assert bounty["approval_count"] == 0
    assert hexnorm(bounty["creator"]) == hexnorm(addr_of(direct_alice))


def test_duplicate_bounty_id_is_rejected(direct_vm, direct_deploy, direct_alice):
    instance = direct_deploy(CONTRACT_PATH)
    direct_vm.sender = direct_alice
    instance.create_bounty(BOUNTY_ID, TITLE, CRITERIA)

    with direct_vm.expect_revert("Bounty already exists"):
        instance.create_bounty(BOUNTY_ID, TITLE, CRITERIA)

    assert instance.get_stats()["total_bounties"] == 1


@pytest.mark.parametrize(
    "bounty_id,title,criteria,expected",
    [
        ("", TITLE, CRITERIA, "bounty_id is too short"),
        (BOUNTY_ID, "ab", CRITERIA, "title is too short"),
        (BOUNTY_ID, TITLE, "too short", "criteria is too short"),
    ],
)
def test_create_bounty_rejects_bad_input(
    direct_vm, direct_deploy, direct_alice, bounty_id, title, criteria, expected
):
    instance = direct_deploy(CONTRACT_PATH)
    direct_vm.sender = direct_alice

    with direct_vm.expect_revert(expected):
        instance.create_bounty(bounty_id, title, criteria)

    assert instance.get_stats()["total_bounties"] == 0


def test_only_creator_can_close_bounty(contract, direct_vm, direct_alice, direct_bob):
    direct_vm.sender = direct_bob
    with direct_vm.expect_revert("Only the bounty creator"):
        contract.close_bounty(BOUNTY_ID)

    direct_vm.sender = direct_alice
    contract.close_bounty(BOUNTY_ID)
    assert contract.get_bounty(BOUNTY_ID)["status"] == "CLOSED"

    with direct_vm.expect_revert("already closed"):
        contract.close_bounty(BOUNTY_ID)


def test_unknown_bounty_close_is_rejected(contract, direct_vm, direct_alice):
    with direct_vm.expect_revert("Unknown bounty"):
        contract.close_bounty("does-not-exist")


# --------------------------------------------------------------------------- #
# Happy paths: consensus verdict stored on-chain
# --------------------------------------------------------------------------- #
def test_good_proof_is_approved_and_counted(contract, direct_vm, direct_bob):
    direct_vm.mock_llm(PROMPT_MARKER, approve())
    direct_vm.sender = direct_bob

    result = contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert result["decision"] == "APPROVED"
    assert result["participant"].lower() == addr_of(direct_bob).lower()
    assert result["attempts"] == 1
    assert result["reason"].startswith("All 12 sections")

    submission = contract.get_submission(BOUNTY_ID, addr_of(direct_bob))
    assert submission["found"] is True
    assert submission["decision"] == "APPROVED"

    bounty = contract.get_bounty(BOUNTY_ID)
    assert bounty["submission_count"] == 1
    assert bounty["approval_count"] == 1

    stats = contract.get_stats()
    assert stats["total_submissions"] == 1
    assert stats["total_approvals"] == 1
    assert stats["active_bounties"] == 1


def test_vague_proof_is_rejected_and_counted(contract, direct_vm, direct_bob):
    direct_vm.mock_llm(PROMPT_MARKER, reject())
    direct_vm.sender = direct_bob

    result = contract.submit_and_verify_proof(BOUNTY_ID, VAGUE_PROOF)

    assert result["decision"] == "REJECTED"
    bounty = contract.get_bounty(BOUNTY_ID)
    assert bounty["submission_count"] == 1
    assert bounty["approval_count"] == 0
    stats = contract.get_stats()
    assert stats["total_submissions"] == 1
    assert stats["total_approvals"] == 0


def test_rejected_participant_may_resubmit_with_better_proof(contract, direct_vm, direct_bob):
    direct_vm.sender = direct_bob
    direct_vm.mock_llm(PROMPT_MARKER, reject())
    contract.submit_and_verify_proof(BOUNTY_ID, MENTION_ONLY_PROOF)

    direct_vm.clear_mocks()
    direct_vm.mock_llm(PROMPT_MARKER, approve())
    result = contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert result["decision"] == "APPROVED"
    assert result["attempts"] == 2
    bounty = contract.get_bounty(BOUNTY_ID)
    assert bounty["submission_count"] == 1  # same participant, same slot
    assert bounty["approval_count"] == 1


def test_proof_url_falls_back_to_text_when_page_is_unavailable(contract, direct_vm, direct_bob):
    direct_vm.mock_web(r".*example\.com/translation.*", {"status": 503, "body": "upstream down"})
    direct_vm.mock_llm(PROMPT_MARKER, approve("Text evidence alone covers all criteria."))
    direct_vm.sender = direct_bob

    result = contract.submit_and_verify_proof(
        BOUNTY_ID, GOOD_PROOF, "https://example.com/translation"
    )

    assert result["decision"] == "APPROVED"  # the missing page did not block settlement
    assert contract.get_submission(BOUNTY_ID, addr_of(direct_bob))["has_url"] is True


# --------------------------------------------------------------------------- #
# Guards that must run before (or instead of) paying for consensus
# --------------------------------------------------------------------------- #
def test_short_proof_is_rejected_without_calling_the_evaluator(contract, direct_vm, direct_bob):
    direct_vm.sender = direct_bob

    with direct_vm.expect_revert("proof_text is too short"):
        contract.submit_and_verify_proof(BOUNTY_ID, "did it")

    assert contract.get_submission(BOUNTY_ID, addr_of(direct_bob))["found"] is False
    assert contract.get_stats()["total_submissions"] == 0


def test_unknown_bounty_submission_is_rejected(contract, direct_vm, direct_bob):
    direct_vm.sender = direct_bob
    with direct_vm.expect_revert("Unknown bounty"):
        contract.submit_and_verify_proof("no-such-bounty", GOOD_PROOF)


def test_closed_bounty_accepts_no_submission(contract, direct_vm, direct_alice, direct_bob):
    contract.close_bounty(BOUNTY_ID)
    direct_vm.sender = direct_bob

    with direct_vm.expect_revert("Bounty is closed"):
        contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert contract.get_submission(BOUNTY_ID, addr_of(direct_bob))["found"] is False


def test_bad_proof_url_is_rejected_deterministically(contract, direct_vm, direct_bob):
    direct_vm.sender = direct_bob
    with direct_vm.expect_revert("proof_url must start with"):
        contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF, "javascript:alert(1)")

    with direct_vm.expect_revert("proof_url is too long"):
        contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF, "https://example.com/" + "a" * 400)


def test_approved_participant_cannot_submit_twice(contract, direct_vm, direct_bob):
    direct_vm.sender = direct_bob
    direct_vm.mock_llm(PROMPT_MARKER, approve())
    contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    with direct_vm.expect_revert("approved proof already exists"):
        contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert contract.get_stats()["total_submissions"] == 1
    assert contract.get_bounty(BOUNTY_ID)["approval_count"] == 1


# --------------------------------------------------------------------------- #
# Evaluator misbehaviour: no partial state may survive
# --------------------------------------------------------------------------- #
def test_malformed_evaluator_output_leaves_state_untouched(
    contract, direct_vm, direct_bob, direct_alice
):
    direct_vm.mock_llm(PROMPT_MARKER, llm_text("I think this proof is fine, probably."))
    direct_vm.sender = direct_bob

    with direct_vm.expect_revert("[LLM_ERROR]"):
        contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert contract.get_submission(BOUNTY_ID, addr_of(direct_bob))["found"] is False
    bounty = contract.get_bounty(BOUNTY_ID)
    assert bounty["submission_count"] == 0
    assert bounty["approval_count"] == 0
    assert contract.get_stats()["total_submissions"] == 0


def test_invalid_decision_value_leaves_state_untouched(contract, direct_vm, direct_bob):
    direct_vm.mock_llm(
        PROMPT_MARKER,
        llm_json({"decision": "MAYBE", "confidence": 50, "reason": "unclear"}),
    )
    direct_vm.sender = direct_bob

    with direct_vm.expect_revert("[LLM_ERROR]"):
        contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert contract.get_submission(BOUNTY_ID, addr_of(direct_bob))["found"] is False
    assert contract.get_stats()["total_submissions"] == 0


def test_missing_reason_still_settles(contract, direct_vm, direct_bob):
    direct_vm.mock_llm(PROMPT_MARKER, llm_json({"decision": "approved"}))
    direct_vm.sender = direct_bob

    result = contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert result["decision"] == "APPROVED"
    assert result["reason"] == "no reason provided by evaluator"


# --------------------------------------------------------------------------- #
# Validator comparison (replay the captured validator with different mocks)
# --------------------------------------------------------------------------- #
def test_validator_agrees_with_same_evidence(contract, direct_vm, direct_bob):
    direct_vm.mock_llm(PROMPT_MARKER, approve())
    direct_vm.sender = direct_bob
    contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    assert direct_vm.run_validator() is True


def test_validator_disagrees_when_second_evaluation_differs(contract, direct_vm, direct_bob):
    direct_vm.mock_llm(PROMPT_MARKER, approve())
    direct_vm.sender = direct_bob
    contract.submit_and_verify_proof(BOUNTY_ID, GOOD_PROOF)

    direct_vm.clear_mocks()
    direct_vm.mock_llm(PROMPT_MARKER, reject())

    assert direct_vm.run_validator() is False


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #
def test_list_bounties_and_stats(contract, direct_vm, direct_alice, direct_bob):
    direct_vm.sender = direct_alice
    contract.create_bounty("second-bounty", "Second bounty title", "Post a public review of GenLayer.")

    listing = contract.list_bounties()
    assert listing["total"] == 2
    assert listing["truncated"] is False
    assert [item["bounty_id"] for item in listing["items"]] == [BOUNTY_ID, "second-bounty"]

    contract.close_bounty("second-bounty")
    stats = contract.get_stats()
    assert stats["total_bounties"] == 2
    assert stats["active_bounties"] == 1
    assert stats["closed_bounties"] == 1

    missing = contract.get_bounty("nope")
    assert missing["found"] is False


# --------------------------------------------------------------------------- #
# Small helper that keeps the assertions above readable
# --------------------------------------------------------------------------- #
def addr_of(fixture_address) -> str:
    """Turn a genlayer-test account fixture into the 0x hex string the contract speaks."""
    if hasattr(fixture_address, "as_hex"):
        return fixture_address.as_hex
    return "0x" + bytes(fixture_address).hex()


def hexnorm(value) -> str:
    """Addresses may surface as `0xabc…`, `abc…`, bytes or Address; normalize them."""
    if hasattr(value, "as_hex"):
        text = value.as_hex
    elif isinstance(value, (bytes, bytearray)):
        text = bytes(value).hex()
    else:
        text = str(value)
    return text.lower().replace("0x", "")
