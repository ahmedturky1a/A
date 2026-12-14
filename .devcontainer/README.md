# Claude Creative Studio: free server

This codespace runs the app's server for free. It sets itself up the first time (about 5 minutes) and
starts the server every time the codespace starts.

**When you see "Claude Creative Studio server is running" in the terminal below, go back to the app and
tap "Find my server".** The app connects by itself.

- Keep this tab open while you use the app. A codespace stops after 30 minutes without use; open the same
  link from the app ("Start the free server") to start it again. Your projects are kept.
- The server's public address changes on every start. The server writes it to the branch `ccs-server` of
  this repository, which is where the app reads it.
- Logs: `/tmp/ccs/server.log`, `/tmp/ccs/tunnel.log`. Restart by hand: `bash .devcontainer/start.sh`.

## بالعربي

هذي الصفحة تشغّل خادم التطبيق مجاناً. أول مرة تاخذ حوالي 5 دقائق.
لما تظهر جملة "Claude Creative Studio server is running" بالأسفل، ارجع للتطبيق واضغط "ابحث عن خادمي".
خلّي هذي الصفحة مفتوحة وانت تستخدم التطبيق. إذا توقف، افتح نفس الزر من التطبيق ويرجع يشتغل وشغلك محفوظ.
