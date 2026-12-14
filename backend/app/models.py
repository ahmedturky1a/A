"""Imports every module's tables so metadata (create_all / Alembic) sees all of them."""
from app.modules.users import models as _users  # noqa: F401
from app.modules.organizations import models as _orgs  # noqa: F401
from app.modules.authentication import models as _auth  # noqa: F401
from app.modules.audit_logs import models as _audit  # noqa: F401
from app.modules.notifications import models as _notifications  # noqa: F401
from app.modules.subscriptions import models as _subs  # noqa: F401
from app.modules.billing import models as _billing  # noqa: F401
from app.modules.projects import models as _projects  # noqa: F401
from app.modules.media import models as _media  # noqa: F401
from app.modules.uploads import idempotency as _idem  # noqa: F401
from app.modules.jobs import models as _jobs  # noqa: F401
from app.modules.model_router import models as _router  # noqa: F401
from app.modules.agents import models as _agents  # noqa: F401
from app.modules.branding import models as _branding  # noqa: F401
