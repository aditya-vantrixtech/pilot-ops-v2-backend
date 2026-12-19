"""Who may see / change an employee's appraisal data.

Three ways to be allowed, none of which needs a permission key:
  * self    - the record belongs to the caller's linked employee (`CurrentUser.employee_id`)
  * manager - the record's employee reports to the caller (`employees.manager_id`)
Plus HR / admin through the `appraisals:*` permissions. Records the caller may not see are
answered with 404, never 403, so their existence is not revealed.
"""

from dataclasses import dataclass

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.employee import Employee
from app.schemas.common import CurrentUser


@dataclass(frozen=True)
class Relation:
    """How the caller relates to one employee."""

    is_self: bool
    is_manager: bool
    permissions: frozenset[str]

    def can(self, key: str) -> bool:
        return key in self.permissions

    @property
    def can_see(self) -> bool:
        return self.is_self or self.is_manager or self.can("appraisals:view")

    @property
    def privileged(self) -> bool:
        """May act on this employee's goals as their manager / HR. Never true for your own record:
        nobody approves or reshapes their own goals."""
        return not self.is_self and (self.is_manager or self.can("appraisals:edit"))


async def relation(db: AsyncSession, user: CurrentUser, employee_id: str) -> Relation:
    me = user.employee_id
    is_self = me is not None and me == employee_id
    is_manager = False
    if me is not None and not is_self:
        manager_id = (
            await db.execute(select(Employee.manager_id).where(Employee.id == employee_id))
        ).scalar_one_or_none()
        is_manager = manager_id == me
    return Relation(is_self, is_manager, frozenset(user.permissions))


def employee_scope(user: CurrentUser, column) -> ColumnElement[bool] | None:
    """SQL filter limiting `column` (an employee id column) to what the caller may see.

    None = no limit (caller has `appraisals:view`). 403 if the caller is neither HR nor linked to
    an employee, since there is then nothing they could ever see.
    """
    if "appraisals:view" in user.permissions:
        return None
    me = user.employee_id
    if me is None:
        raise AppError(403, "Your account is not linked to an employee", code="forbidden")
    reports = select(Employee.id).where(Employee.manager_id == me)
    return or_(column == me, column.in_(reports))
