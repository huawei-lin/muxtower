from pydantic import BaseModel, ConfigDict, Field, SecretStr

from muxtower.agents.account_models import AccountInfo
from muxtower.agents.logins.ports import LoginStatus

MAX_LOGIN_INPUT = 4096  # a pasted code or URL; the app checks its field's limit against the contract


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

    text: SecretStr = Field(min_length=1, max_length=MAX_LOGIN_INPUT)
