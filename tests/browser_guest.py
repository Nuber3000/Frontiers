"""Choose guest play on the first startup dialog of unrelated browser scenarios."""

GUEST_ON_ENTRY = """(() => {
  const observer = new MutationObserver(() => {
    const dialog = document.getElementById('account-auth-dialog');
    const guest = document.getElementById('account-auth-guest');
    if (dialog?.open && guest) { observer.disconnect(); guest.click(); }
  });
  observer.observe(document, {subtree:true, childList:true, attributes:true, attributeFilter:['open']});
})();"""
