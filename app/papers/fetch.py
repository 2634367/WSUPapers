"""One HTTPS request to another service, for titles.py and prma.py. It uses the
webhooks sender's dialler, which checks every address DNS answers, so a name
that resolves to something private gets nowhere. http.client reads no proxy
settings and follows no redirects."""
from __future__ import annotations

import http.client
import socket
import ssl
import threading
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.webhooks import _guarded_dialler

MAX_BYTES = 2 * 1024 * 1024


class FetchError( Exception ):
    """No answer worth reading: unreachable, too slow or too large."""


@dataclass
class Answer:
    status: int
    location: str
    body: bytes


def fetch( method: str , url: str , headers: dict[ str , str ] , body: bytes | None = None , timeout: float = 10 , allow_private: bool = False ) -> Answer:
    parts = urlsplit( url )
    target = ( parts.path or "/" ) + ( f"?{parts.query}" if parts.query else "" )
    connection: http.client.HTTPConnection
    if parts.scheme == "https":
        connection = http.client.HTTPSConnection( parts.hostname or "" , parts.port , timeout=timeout , context=ssl.create_default_context() )
    else:
        connection = http.client.HTTPConnection( parts.hostname or "" , parts.port , timeout=timeout )
    connection._create_connection = _guarded_dialler( allow_private )  # type: ignore[attr-defined]

    # A socket timeout is per read; this is the limit on the whole request.
    def hang_up() -> None:
        if connection.sock is not None:
            try:
                connection.sock.shutdown( socket.SHUT_RDWR )
            except OSError:
                pass

    deadline = threading.Timer( timeout , hang_up )
    deadline.daemon = True
    deadline.start()
    try:
        connection.request( method , target , body=body , headers={ "User-Agent": "papers/1.0" , **headers } )
        response = connection.getresponse()
        read = response.read( MAX_BYTES + 1 )
    except ( OSError , http.client.HTTPException , ValueError ) as error:
        raise FetchError( str( error ) or type( error ).__name__ ) from None
    finally:
        deadline.cancel()
        connection.close()
    if len( read ) > MAX_BYTES:
        raise FetchError( "the answer was too large" )
    return Answer( status=response.status , location=response.getheader( "Location" ) or "" , body=read )
