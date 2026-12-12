"""Shared assertions for example builder tests."""


def expect_value_error(call, needle: str, label: str) -> None:
    try:
        call()
    except ValueError as error:
        if needle not in str(error):
            raise AssertionError(f"{label}: wrong message {str(error)!r}") from None
        return
    raise AssertionError(f"{label}: no ValueError raised")
