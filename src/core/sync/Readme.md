<!-- human-comments-only -->

# Synchronization

This module handles logic to synchronize multiple Exqui clients in a session.

## Trust Model

Synchronization handles peers crashing or otherwise vanishing, not peers
acting maliciously.
Since every peer can edit the whole document, a certain level of trust is
assumed.

## Network Split

To resolve issues with a session, network splitting is used.
For example if `peer_a` has not received messages from `peer_b` for a certain time,
it sends a "Network Split" message, informing other peers that `peer_a` and `peer_b`
no longer share a session.
Other peers that receive this message act accordingly in this order:
* Should `peer_b` receive the message, it will announce a split with `peer_a`.
* If `peer_a` is the session author, any `peer_c` will confirm the split.
* If `peer_c` has not received any messages from `peer_b` for at least half the
  timeout, it confirms the split.
* If `peer_c` still receives messages from `peer_b` it will announce a split
  with whichever of `peer_a` or `peer_b` has participated in the session shorter.
    * If `peer_c` is the session author, it will announce this immediately.
    * Non-author peers will hold back the split message for a short time, to allow the session author to decide.

A peer confirms a network split by sending a network split message of its own, splitting the other peer off from itself.
Peers that have already split from an announced peer don't react again.

### Cut

When peers are removed, the remaining peers must agree on the last kept message
of each removed peer, the "cut".
Each split message carries the latest message its sender has from the removed peer.
The agreed upon cut is the latest of all of these.

For the session to use the same cut, each peer waits for:
* Split messages from every peer it has not split from itself.
* Messages up to the cut for peers it is splitting from.
  Later ones are held back.

Since peers synchronize messages among one another, a split message from another
peer pointing to a later cut is delayed until the messages for this later cut
were received.
A cut can thus never become earlier.
Splits waiting on each other, e.g. when two peers vanish at once, complete together.
