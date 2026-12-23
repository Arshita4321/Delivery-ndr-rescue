from enum import StrEnum


class ConversationState(StrEnum):
    NEW = "NEW"
    CONTACT_PENDING = "CONTACT_PENDING"
    ACTIVE = "ACTIVE"
    AWAITING_CUSTOMER = "AWAITING_CUSTOMER"
    VALIDATING = "VALIDATING"
    WRITE_PENDING = "WRITE_PENDING"
    RESCUED = "RESCUED"
    RTO_CONFIRMED = "RTO_CONFIRMED"
    OPTED_OUT = "OPTED_OUT"
    HUMAN_HANDOFF = "HUMAN_HANDOFF"
    CLOSED = "CLOSED"
    FAILED = "FAILED"


TERMINAL_STATES = frozenset({
    ConversationState.RESCUED,
    ConversationState.RTO_CONFIRMED,
    ConversationState.OPTED_OUT,
    ConversationState.CLOSED,
})

ALLOWED_TRANSITIONS: dict[ConversationState, frozenset[ConversationState]] = {
    ConversationState.NEW: frozenset({
        ConversationState.CONTACT_PENDING,
        ConversationState.ACTIVE,
        ConversationState.AWAITING_CUSTOMER,
        ConversationState.OPTED_OUT,
        ConversationState.HUMAN_HANDOFF,
        ConversationState.FAILED,
    }),
    ConversationState.CONTACT_PENDING: frozenset({
        ConversationState.ACTIVE,
        ConversationState.AWAITING_CUSTOMER,
        ConversationState.OPTED_OUT,
        ConversationState.HUMAN_HANDOFF,
        ConversationState.FAILED,
    }),
    ConversationState.ACTIVE: frozenset({
        ConversationState.AWAITING_CUSTOMER,
        ConversationState.VALIDATING,
        ConversationState.WRITE_PENDING,
        ConversationState.OPTED_OUT,
        ConversationState.HUMAN_HANDOFF,
        ConversationState.CLOSED,
        ConversationState.FAILED,
    }),
    ConversationState.AWAITING_CUSTOMER: frozenset({
        ConversationState.ACTIVE,
        ConversationState.VALIDATING,
        ConversationState.WRITE_PENDING,
        ConversationState.OPTED_OUT,
        ConversationState.HUMAN_HANDOFF,
        ConversationState.CLOSED,
        ConversationState.FAILED,
    }),
    ConversationState.VALIDATING: frozenset({
        ConversationState.ACTIVE,
        ConversationState.AWAITING_CUSTOMER,
        ConversationState.WRITE_PENDING,
        ConversationState.OPTED_OUT,
        ConversationState.HUMAN_HANDOFF,
        ConversationState.FAILED,
    }),
    ConversationState.WRITE_PENDING: frozenset({
        ConversationState.RESCUED,
        ConversationState.RTO_CONFIRMED,
        ConversationState.OPTED_OUT,
        ConversationState.WRITE_PENDING,
        ConversationState.HUMAN_HANDOFF,
        ConversationState.FAILED,
    }),
    ConversationState.HUMAN_HANDOFF: frozenset({
        ConversationState.ACTIVE,
        ConversationState.AWAITING_CUSTOMER,
        ConversationState.OPTED_OUT,
        ConversationState.CLOSED,
        ConversationState.RESCUED,
        ConversationState.RTO_CONFIRMED,
    }),
    ConversationState.FAILED: frozenset({
        ConversationState.WRITE_PENDING,
        ConversationState.HUMAN_HANDOFF,
        ConversationState.OPTED_OUT,
        ConversationState.CLOSED,
    }),
    # Terminal states: cannot silently reopen.
    ConversationState.RESCUED: frozenset({ConversationState.OPTED_OUT}),
    ConversationState.RTO_CONFIRMED: frozenset({ConversationState.OPTED_OUT}),
    ConversationState.OPTED_OUT: frozenset(),
    ConversationState.CLOSED: frozenset({ConversationState.OPTED_OUT}),
}


class InvalidTransitionError(ValueError):
    pass


def transition_state(current: str | ConversationState, target: str | ConversationState) -> ConversationState:
    cur = ConversationState(current)
    tgt = ConversationState(target)
    if cur == tgt:
        return cur
    if tgt not in ALLOWED_TRANSITIONS[cur]:
        raise InvalidTransitionError(f"Illegal state transition: {cur.value} -> {tgt.value}")
    return tgt
