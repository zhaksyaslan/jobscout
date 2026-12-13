"""Local API + static UI. Run: .venv/bin/python web_app.py"""

import asyncio
from contextlib import asynccontextmanager, suppress
import json
import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from urllib.parse import unquote

from outreach_store import OutreachStore, ConflictError
import outreach_service

import history_collector as collector
from history_store import HistoryStore
import telegram_service
from telegram_links import message_url

STATIC = Path(__file__).resolve().parent / 'web'
log = logging.getLogger(__name__)


class SearchInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    chat_ids: list[StrictInt] = Field(min_length=1, max_length=100)
    date_from: str
    date_to: str
    keywords: list[str] = Field(default_factory=list, max_length=100)


class RecipientInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    contact: str = Field(min_length=1, max_length=200)


class LinkInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    collection_id: str
    chat_id: StrictInt
    message_id: StrictInt


class DraftInput(LinkInput):
    recipient_id: StrictInt
    resume_id: str
    text: str = Field(min_length=1, max_length=1000)


class ConfirmInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirmation_token: str = Field(min_length=32, max_length=32)


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    outcome: Literal['sent', 'not_sent']
    verified: Literal[True]


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    default_resume: str | None = None
    template: str = Field(min_length=1, max_length=1000)


async def validated(request, model):
    try:
        return model.model_validate(await payload(request))
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from None


class Runner:
    def __init__(self, store):
        self.store = store
        self.task = None
        self.active_id = None
        self.errors = {}

    def running(self, collection_id):
        return self.active_id == collection_id and self.task is not None and not self.task.done()

    def start(self, collection_id):
        if self.task and not self.task.done():
            if self.active_id == collection_id:
                return  # idempotent start
            raise HTTPException(409, 'Уже выполняется другой поиск. Остановите его перед запуском.')
        state = self.store.get(collection_id)
        if state['status'] == 'completed':
            return
        self.errors.pop(collection_id, None)
        self.active_id = collection_id
        self.task = asyncio.create_task(self.run(collection_id))

    async def run(self, collection_id):
        try:
            while True:
                state = await collector.collect_history(collection_id, store=self.store)
                # Surface source failures instead of repeatedly retrying them.
                if state['status'] != 'pending':
                    break
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('Collection failed: %s', collection_id)
            self.errors[collection_id] = 'Сбор прерван ошибкой backend. Подробности в журнале сервера.'

    async def stop(self, collection_id=None):
        if self.task and not self.task.done() and (collection_id is None or self.active_id == collection_id):
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

    def state(self, collection_id):
        result = self.store.get(collection_id)
        result['vacancy_count'] = self.store.list_messages(collection_id,limit=1,vacancies_only=True)['total']
        result['running'] = self.running(collection_id)
        result['run_error'] = self.errors.get(collection_id)
        return result


async def payload(request):
    if request.headers.get('content-type', '').split(';')[0] != 'application/json':
        raise HTTPException(415, 'Ожидается application/json')
    body = await request.body()
    if len(body) > 65536:
        raise HTTPException(413, 'Слишком большой запрос')
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(422, 'Некорректный JSON') from None


def paging(request):
    try:
        limit = int(request.query_params.get('limit', '24'))
        offset = int(request.query_params.get('offset', '0'))
    except ValueError:
        raise HTTPException(422, 'limit и offset должны быть целыми числами') from None
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(422, 'limit: 1..100; offset: от 0')
    return limit, offset


def create_app(store=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.store = store if store is not None else HistoryStore()
        app.state.runner = Runner(app.state.store)
        app.state.outreach = OutreachStore(app.state.store)
        app.state.outreach.recover_interrupted()
        try:
            yield
        finally:
            await app.state.runner.stop()

    async def home(request):
        return FileResponse(STATIC / 'index.html')

    async def chats(request):
        try:
            folder = request.query_params.get('folder_id')
            if folder is None:
                raise HTTPException(422, 'Выберите папку Telegram')
            return JSONResponse(await telegram_service.get_folder_chats(int(folder)))
        except HTTPException:
            raise
        except Exception:
            log.exception('Failed to load Telegram chats')
            raise HTTPException(502, 'Не удалось загрузить чаты. Проверьте авторизацию и журнал сервера.')

    async def folders(request):
        return JSONResponse(await telegram_service.get_folders())

    async def collections(request):
        if request.method == 'GET':
            return JSONResponse([request.app.state.runner.state(item['id'])
                                 for item in request.app.state.store.list_collections()])
        try:
            model = SearchInput.model_validate(await payload(request))
            created = collector.create_collection(**model.model_dump(), store=request.app.state.store)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from None
        return JSONResponse(created, status_code=201)

    async def collection(request):
        return JSONResponse(request.app.state.runner.state(request.path_params['collection_id']))

    async def start(request):
        await payload(request)
        cid = request.path_params['collection_id']
        request.app.state.runner.start(cid)
        return JSONResponse(request.app.state.runner.state(cid), status_code=202)

    async def stop(request):
        await payload(request)
        cid = request.path_params['collection_id']
        request.app.state.store.get(cid)
        await request.app.state.runner.stop(cid)
        return JSONResponse(request.app.state.runner.state(cid))

    async def messages(request):
        limit, offset = paging(request)
        order = request.query_params.get('order', 'desc')
        if order not in ('asc', 'desc'):
            raise HTTPException(422, 'Invalid date order')
        application_filter=request.query_params.get('application_filter','all')
        if application_filter not in ('all','applied','unapplied'):
            raise HTTPException(422,'Invalid application filter')
        page = request.app.state.store.list_messages(request.path_params['collection_id'], limit,
            offset, order, application_filter, vacancies_only=True)
        return JSONResponse(page)

    async def message(request):
        params = request.path_params
        msg = request.app.state.store.get_message(
            params['collection_id'], params['chat_id'], params['message_id'])
        msg['outreach'] = request.app.state.outreach.context(
            params['collection_id'], params['chat_id'], params['message_id'])
        msg['telegram_url'] = message_url(msg['chat_id'], msg['id'])
        msg['contact_candidates'] = outreach_service.contact_candidates(msg['text'])
        return JSONResponse(msg)

    async def resumes(request):
        outreach = request.app.state.outreach
        if request.method == 'GET':
            return JSONResponse(outreach.settings())
        if request.headers.get('content-type', '').split(';')[0] != 'application/pdf':
            raise HTTPException(415, 'Ожидается application/pdf')
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 10 * 1024 * 1024:
                raise HTTPException(413, 'Максимальный размер PDF: 10 МБ')
        try:
            result = outreach.upload(unquote(request.headers.get('x-filename', 'resume.pdf')), bytes(data))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return JSONResponse(result, status_code=201)

    async def resume_file(request):
        outreach = request.app.state.outreach
        resume = outreach.get_resume(request.path_params['resume_id'])
        return FileResponse(outreach.resume_path(resume['id']), media_type='application/pdf',
                            filename=resume['filename'], content_disposition_type='inline')

    async def settings(request):
        model = await validated(request, SettingsInput)
        try:
            outreach_service.validate_text(model.template)
            result = request.app.state.outreach.set_settings(model.default_resume, model.template)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return JSONResponse(result)

    async def recipients(request):
        outreach = request.app.state.outreach
        if request.method == 'GET':
            return JSONResponse(outreach.list_recipients())
        model = await validated(request, RecipientInput)
        try:
            resolved = await outreach_service.resolve_recipient(model.contact)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except Exception:
            log.exception('Recipient resolution failed')
            raise HTTPException(502, 'Не удалось проверить получателя в Telegram. Проверьте контакт и соединение.')
        return JSONResponse(outreach.save_recipient(resolved), status_code=201)

    async def recipient_link(request):
        model = await validated(request, LinkInput)
        try:
            recipient_id = int(request.path_params['recipient_id'])
        except ValueError:
            raise HTTPException(422, 'Некорректный ID получателя') from None
        request.app.state.outreach.link_recipient(recipient_id, **model.model_dump())
        return JSONResponse({'success': True})

    async def applications(request):
        outreach = request.app.state.outreach
        if request.method == 'GET':
            rid = request.query_params.get('recipient_id')
            try:
                rid = int(rid) if rid is not None else None
            except ValueError:
                raise HTTPException(422, 'Некорректный ID получателя') from None
            return JSONResponse(outreach.list_applications(rid))
        model = await validated(request, DraftInput)
        try:
            outreach_service.validate_text(model.text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return JSONResponse(outreach.prepare(**model.model_dump()), status_code=201)

    async def application(request):
        return JSONResponse(request.app.state.outreach.get_application(request.path_params['application_id']))

    async def send_application(request):
        model = await validated(request, ConfirmInput)
        result = await outreach_service.send_application(request.app.state.outreach,
            request.path_params['application_id'], model.confirmation_token)
        return JSONResponse(result)

    async def review_application(request):
        model = await validated(request, ReviewInput)
        result = request.app.state.outreach.reconcile(request.path_params['application_id'], model.outcome)
        return JSONResponse(result)

    async def conflict_error(request, exc):
        return JSONResponse({'error': str(exc)}, status_code=409)

    async def http_error(request, exc):
        return JSONResponse({'error': exc.detail}, status_code=exc.status_code)

    async def value_error(request, exc):
        return JSONResponse({'error': str(exc)}, status_code=404)

    app = Starlette(lifespan=lifespan, routes=[
        Route('/', home), Route('/api/chats', chats), Route('/api/folders', folders),
        Route('/api/collections', collections, methods=['GET', 'POST']),
        Route('/api/collections/{collection_id}', collection),
        Route('/api/collections/{collection_id}/start', start, methods=['POST']),
        Route('/api/collections/{collection_id}/stop', stop, methods=['POST']),
        Route('/api/collections/{collection_id}/messages', messages),
        Route('/api/collections/{collection_id}/messages/{chat_id}/{message_id:int}', message),
        Route('/api/resumes', resumes, methods=['GET', 'POST']),
        Route('/api/resumes/{resume_id}/file', resume_file),
        Route('/api/outreach/settings', settings, methods=['PUT']),
        Route('/api/recipients', recipients, methods=['GET', 'POST']),
        Route('/api/recipients/{recipient_id}/vacancies', recipient_link, methods=['POST']),
        Route('/api/applications', applications, methods=['GET', 'POST']),
        Route('/api/applications/{application_id}', application),
        Route('/api/applications/{application_id}/send', send_application, methods=['POST']),
        Route('/api/applications/{application_id}/review', review_application, methods=['POST']),
        Mount('/assets' , StaticFiles(directory=STATIC)),
    ], exception_handlers={HTTPException: http_error, ValueError: value_error, ConflictError: conflict_error})
    async def local_boundary(request: Request, call_next):
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('origin')
            if origin and origin != f'{request.url.scheme}://{request.headers.get("host", "")}':
                return JSONResponse({'error': 'Origin запрещён'}, status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=local_boundary)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])
    return app


if __name__ == '__main__':
    import uvicorn
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=8000, workers=1)
