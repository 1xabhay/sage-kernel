//! Which tools run without asking the owner (claim `outside_needs_owner`; proved in lib.rs by Kani).
use sage_core::{Tier, runs_without_owner};

#[test]
fn only_read_body_and_sandboxed_change_run_without_the_owner() {
    for (tier, sandbox, runs) in [
        (Tier::Read, false, true),
        (Tier::Read, true, true),
        (Tier::Body, false, true),
        (Tier::Body, true, true),
        (Tier::Change, false, false),
        (Tier::Change, true, true),
        (Tier::Outside, false, false),
        (Tier::Outside, true, false),
    ] {
        assert_eq!(
            runs_without_owner(tier, sandbox),
            runs,
            "{tier:?} sandbox={sandbox}"
        );
    }
}
