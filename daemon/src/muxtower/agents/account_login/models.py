from pydantic import BaseModel, ConfigDict, SecretStr

from muxtower.agents.account_models import AccountInfo
from muxtower.agents.logins.ports import LoginStatus


class AccountLoginInfo(AccountInfo):
    status: LoginStatus


class LoginAttempt(BaseModel):
    id: str


class LoginScreen(BaseModel):
    screen: str | None = None
    status: LoginStatus | None = None
    timed_out: bool = False


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: SecretStr
