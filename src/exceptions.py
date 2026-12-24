from fastapi import HTTPException, status


class UnauthorizedException(HTTPException):
    """
    Exception raised when authentication fails (HTTP 401).
    """
    def __init__(self, detail: str):
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "APIKey"},
        )


class ConflictException(HTTPException):
    """
    Exception raised when a conflict occurs (HTTP 409).
    """
    def __init__(self, detail: str):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail=detail,
        )


class NotFoundException(HTTPException):
    """
    Exception raised when a resource is not found (HTTP 404).
    """
    def __init__(self, detail: str):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=detail,
        )
