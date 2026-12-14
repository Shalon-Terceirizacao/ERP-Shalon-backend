#!/usr/bin/env python3
"""
Generate a JWT token for testing (prints to stdout).

Usage:
  python scripts/generate_token.py --user-id test-user --role admin --secret test-secret

If `--secret` is omitted the script will try to read `JWT_SECRET_KEY` from the environment.
"""
import argparse
import os
from datetime import datetime, timedelta, timezone

import jwt


def main():
    parser = argparse.ArgumentParser(description="Generate JWT token for testing")
    parser.add_argument("--user-id", required=True, help="sub (user id) for the token")
    parser.add_argument("--role", required=True, help="role to include in the token")
    parser.add_argument("--secret", required=False, help="JWT secret (overrides env JWT_SECRET_KEY)")
    parser.add_argument("--hours", type=float, default=6, help="expiration in hours (default: 6)")
    args = parser.parse_args()

    secret = args.secret or os.getenv("JWT_SECRET_KEY")
    if not secret:
        print("Error: provide --secret or set JWT_SECRET_KEY in environment")
        raise SystemExit(1)

    now = datetime.now(timezone.utc)
    payload = {
        "sub": args.user_id,
        "role": args.role,
        "iat": now,
        "exp": now + timedelta(hours=args.hours),
    }

    token = jwt.encode(payload, secret, algorithm="HS256")
    # jwt.encode may return bytes in some pyjwt versions
    if isinstance(token, bytes):
        token = token.decode()
    print(token)


if __name__ == "__main__":
    main()
