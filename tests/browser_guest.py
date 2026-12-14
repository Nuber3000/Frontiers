"""A returning guest session for browser scenarios unrelated to initial sign-in."""

GUEST_SESSION = "try { sessionStorage.setItem('frontiers.account-guest', '1'); } catch {}"
