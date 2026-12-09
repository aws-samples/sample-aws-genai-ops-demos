"""
Orders API of the resilience review demo (HTTP API, payload format 2.0, IAM-authorised routes).

    GET  /orders              the 20 most recent orders found in one page
    GET  /orders/{orderId}    one order
    POST /orders              create an order: {"customerId": "...", "totalCents": 1234}

The function runs in two isolated subnets. It reaches DynamoDB through the gateway endpoint
and Secrets Manager through the interface endpoint (private DNS): the only paths out of the
VPC. The payment-provider key is read once per cold start, which is why the Secrets Manager
endpoint matters to every AZ the function runs in.

deploy-all invokes the function once with {"seed": 2000} to load deterministic orders, so the
table reads as real source-of-truth data. Re-running the seed overwrites the same items.
"""

import json
import os
import random
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3

TABLE = boto3.resource('dynamodb').Table(os.environ['TABLE_NAME'])
SECRETS = boto3.client('secretsmanager')
SECRET_ARN = os.environ['SECRET_ARN']
STATUSES = ['PLACED', 'PAID', 'SHIPPED', 'DELIVERED', 'REFUNDED']

_provider = None


def _payment_provider() -> dict:
    """The payment-provider configuration, read through the interface endpoint at cold start."""
    global _provider
    if _provider is None:
        _provider = json.loads(SECRETS.get_secret_value(SecretId=SECRET_ARN)['SecretString'])
    return _provider


def _json(status: int, body) -> dict:
    return {'statusCode': status, 'headers': {'Content-Type': 'application/json'},
            'body': json.dumps(body, default=lambda v: int(v) if isinstance(v, Decimal) else str(v))}


def _seed(count: int) -> dict:
    rng = random.Random(42)  # nosec B311 - deterministic demo data, not a security use
    now = datetime.now(timezone.utc)
    with TABLE.batch_writer(overwrite_by_pkeys=['orderId']) as batch:
        for i in range(1, count + 1):
            created = now - timedelta(minutes=rng.randint(0, 60 * 24 * 30))
            batch.put_item(Item={
                'orderId': f'ord-{i:06d}',
                'customerId': f'cust-{rng.randint(1, 400):04d}',
                'createdAt': created.isoformat(timespec='seconds'),
                'status': rng.choice(STATUSES),
                'currency': 'EUR',
                'totalCents': rng.randint(500, 45000),
                'lines': rng.randint(1, 6),
            })
    return {'seeded': count, 'table': TABLE.name}


def handler(event, context):
    if 'seed' in event:
        return _seed(max(0, min(int(event['seed']), 10000)))

    _payment_provider()
    route = event.get('routeKey', '')
    if route == 'GET /orders/{orderId}':
        order_id = (event.get('pathParameters') or {}).get('orderId', '')
        item = TABLE.get_item(Key={'orderId': order_id}).get('Item')
        return _json(200, item) if item else _json(404, {'message': f'Order {order_id} not found'})
    if route == 'GET /orders':
        items = TABLE.scan(Limit=20).get('Items', [])
        return _json(200, {'orders': items})
    if route == 'POST /orders':
        try:
            body = json.loads(event.get('body') or '{}')
            total = int(body.get('totalCents', 0))
            customer = str(body.get('customerId', ''))[:64]
        except (ValueError, TypeError):
            return _json(400, {'message': 'Body must be JSON with customerId and totalCents'})
        if not customer or total <= 0:
            return _json(400, {'message': 'customerId and a positive totalCents are required'})
        item = {'orderId': f'ord-{uuid.uuid4().hex[:12]}', 'customerId': customer, 'totalCents': total,
                'currency': 'EUR', 'status': 'PLACED', 'lines': 1,
                'createdAt': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'requestedAt': int(time.time())}
        TABLE.put_item(Item=item)
        return _json(201, item)
    return _json(404, {'message': f'Unknown route {route}'})
