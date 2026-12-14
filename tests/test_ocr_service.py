# tests/test_ocr_service.py
#
# تست‌های زنجیره‌ی OCR. هیچ‌کدام واقعاً به شبکه/Google/Azure/Groq وصل
# نمی‌شوند — httpx.AsyncClient و litellm.acompletion هر دو mock می‌شوند،
# دقیقاً همان الگوی tests/test_ai_service.py برای litellm.
#
# تست‌های OcrProviderError (تمایز خطای واقعی provider از «واقعاً متنی
# نبود») و is_configured() در انتهای فایل هستند.

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.services import ocr_service  # noqa: E402
from bme_bot.utils import circuit_breaker  # noqa: E402


class _FakeResponse:
    def __init__(self, json_data, status_code=200, reason_phrase="Error"):
        self._json_data = json_data
        self.status_code = status_code
        self.reason_phrase = reason_phrase
        # request واقعی لازم نیست، httpx.HTTPStatusError فقط ذخیره‌ش می‌کنه؛
        # None هم برای ساخت شیء کافیه (خودِ ocr_service چیزی ازش نمی‌خونه).
        self.request = None

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json_data


class _FakeAsyncClient:
    """جایگزین httpx.AsyncClient برای تست — یک پاسخ از پیش‌تعیین‌شده برمی‌گرداند
    یا یک استثنا raise می‌کند، بدون هیچ تماس شبکه‌ی واقعی."""

    _next_response = None
    _next_exception = None
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, **kwargs):
        type(self).calls.append({"url": url, **kwargs})
        if type(self)._next_exception is not None:
            raise type(self)._next_exception
        return type(self)._next_response


@pytest.fixture(autouse=True)
def _reset_circuit_breakers(monkeypatch):
    monkeypatch.setattr(circuit_breaker, "_registry", {})


@pytest.fixture(autouse=True)
def _reset_fake_client():
    _FakeAsyncClient._next_response = None
    _FakeAsyncClient._next_exception = None
    _FakeAsyncClient.calls = []
    yield


@pytest.fixture(autouse=True)
def _default_no_keys_configured(monkeypatch):
    """پیش‌فرض هر تست: هیچ کلیدی تنظیم نشده — هر تست خودش کلیدهای لازم را ست می‌کند."""
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", None)
    monkeypatch.setattr(config, "AZURE_VISION_KEY", None)
    monkeypatch.setattr(config, "AZURE_VISION_ENDPOINT", None)
    monkeypatch.setattr(config, "GROQ_API_KEY", None)
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google", "azure", "groq_vision"])
    monkeypatch.setattr(ocr_service, "httpx", SimpleNamespace(
        AsyncClient=_FakeAsyncClient,
        Timeout=lambda *a, **k: None,
        # کلاس‌های exception واقعی httpx رو نگه می‌داریم (نه mock) چون
        # _is_retryable و ocr_service._try_google_vision با isinstance
        # روی همین‌ها چک می‌کنن — یه SimpleNamespace بدون این‌ها باعث
        # AttributeError می‌شد به‌محض این‌که کد بهشون می‌رسید.
        HTTPStatusError=httpx.HTTPStatusError,
        TimeoutException=httpx.TimeoutException,
        NetworkError=httpx.NetworkError,
    ))


@pytest.mark.asyncio
async def test_extract_text_raises_unavailable_when_nothing_configured():
    with pytest.raises(ocr_service.OcrServiceUnavailable):
        await ocr_service.extract_text(b"fake-image-bytes")


@pytest.mark.asyncio
async def test_extract_text_returns_google_result_when_configured(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    _FakeAsyncClient._next_response = _FakeResponse(
        {"responses": [{"fullTextAnnotation": {"text": "متن آزمایشی"}}]}
    )

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.text == "متن آزمایشی"
    assert result.provider == "google"


@pytest.mark.asyncio
async def test_extract_text_skips_unconfigured_google_and_uses_azure(monkeypatch):
    monkeypatch.setattr(config, "AZURE_VISION_KEY", "fake-azure-key")
    monkeypatch.setattr(config, "AZURE_VISION_ENDPOINT", "https://example.cognitiveservices.azure.com")
    _FakeAsyncClient._next_response = _FakeResponse(
        {"readResult": {"blocks": [{"lines": [{"text": "خط اول"}, {"text": "خط دوم"}]}]}}
    )

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.text == "خط اول\nخط دوم"
    assert result.provider == "azure"


@pytest.mark.asyncio
async def test_extract_text_falls_through_to_next_provider_on_empty_result(monkeypatch):
    """اگر لایه‌ی اول بدون خطا ولی با متن خالی برگردد، باید لایه‌ی بعدی
    امتحان شود (تصمیم طراحی: اولویت با recall است، نه توقف زودهنگام)."""
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google", "groq_vision"])

    _FakeAsyncClient._next_response = _FakeResponse({"responses": [{}]})  # بدون fullTextAnnotation

    fake_choice = SimpleNamespace(message=SimpleNamespace(content="متن از Groq"))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.text == "متن از Groq"
    assert result.provider == "groq_vision"


@pytest.mark.asyncio
async def test_extract_text_falls_through_to_next_provider_on_error(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google", "groq_vision"])

    _FakeAsyncClient._next_exception = RuntimeError("network boom")

    fake_choice = SimpleNamespace(message=SimpleNamespace(content="متن از Groq"))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.text == "متن از Groq"
    assert result.provider == "groq_vision"


@pytest.mark.asyncio
async def test_ocr_circuit_breaker_skips_provider_after_repeated_failures(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google"])
    calls = 0

    async def failing_provider(_image_bytes):
        nonlocal calls
        calls += 1
        raise RuntimeError("provider down")

    monkeypatch.setitem(ocr_service._PROVIDER_FUNCS, "google", failing_provider)

    for _ in range(3):
        with pytest.raises(ocr_service.OcrProviderError):
            await ocr_service.extract_text(b"fake-image")

    breaker = circuit_breaker.get_breaker("ocr:google")
    assert breaker.state == "open"
    with pytest.raises(ocr_service.OcrProviderError) as exc_info:
        await ocr_service.extract_text(b"fake-image")
    assert "circuit open" in str(exc_info.value.__cause__)

    assert calls == 3


@pytest.mark.asyncio
async def test_unconfigured_ocr_provider_does_not_open_its_circuit(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", None)
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google"])

    for _ in range(4):
        with pytest.raises(ocr_service.OcrServiceUnavailable):
            await ocr_service.extract_text(b"fake-image")

    assert circuit_breaker.get_breaker("ocr:google").state == "closed"


@pytest.mark.asyncio
async def test_extract_text_returns_empty_result_when_all_configured_providers_find_nothing(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google"])
    _FakeAsyncClient._next_response = _FakeResponse({"responses": [{}]})

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.text == ""
    assert result.provider is None


@pytest.mark.asyncio
async def test_google_vision_sends_persian_language_hint(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    _FakeAsyncClient._next_response = _FakeResponse(
        {"responses": [{"fullTextAnnotation": {"text": "ok"}}]}
    )

    await ocr_service.extract_text(b"fake-image-bytes")

    sent_payload = _FakeAsyncClient.calls[0]["json"]
    assert sent_payload["requests"][0]["imageContext"]["languageHints"] == ["fa"]
    assert sent_payload["requests"][0]["features"][0]["type"] == "DOCUMENT_TEXT_DETECTION"


@pytest.mark.asyncio
async def test_google_vision_error_message_never_contains_the_api_key(monkeypatch):
    """رگرسیون: قبلاً response.raise_for_status() پیش‌فرض httpx پیام خطا رو
    مستقیم از URL کامل درخواست می‌ساخت — و چون Google Vision کلید رو
    به‌عنوان query param می‌فرسته (نه header)، همون کلید خام تو پیام خطا
    (و از اونجا به لاگ/هشدار ادمین) می‌افتاد. یه لاگ production واقعی این رو
    تایید کرد. الان باید فقط status code/reason تو پیام باشه، نه کلید."""
    secret_key = "AQ.SuperSecretGoogleVisionKey123"
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", secret_key)
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google"])
    _FakeAsyncClient._next_response = _FakeResponse(
        {}, status_code=401, reason_phrase="Unauthorized",
    )

    with pytest.raises(ocr_service.OcrProviderError) as exc_info:
        await ocr_service.extract_text(b"fake-image-bytes")

    full_text = f"{exc_info.value}\n{exc_info.value.__cause__}"
    assert secret_key not in full_text
    assert "401" in str(exc_info.value.__cause__)


@pytest.mark.asyncio
async def test_azure_vision_uses_read_feature_and_subscription_key_header(monkeypatch):
    monkeypatch.setattr(config, "AZURE_VISION_KEY", "fake-azure-key")
    monkeypatch.setattr(config, "AZURE_VISION_ENDPOINT", "https://example.cognitiveservices.azure.com/")
    _FakeAsyncClient._next_response = _FakeResponse({"readResult": {"blocks": []}})

    await ocr_service.extract_text(b"fake-image-bytes")

    call = _FakeAsyncClient.calls[0]
    assert call["url"] == "https://example.cognitiveservices.azure.com/computervision/imageanalysis:analyze"
    assert call["params"]["features"] == "read"
    assert call["headers"]["Ocp-Apim-Subscription-Key"] == "fake-azure-key"


@pytest.mark.asyncio
async def test_groq_vision_uses_configured_model(monkeypatch):
    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["groq_vision"])
    monkeypatch.setattr(config, "OCR_VISION_MODEL", "groq/qwen/qwen3.6-27b")

    fake_choice = SimpleNamespace(message=SimpleNamespace(content="متن تشخیص‌داده‌شده"))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.text == "متن تشخیص‌داده‌شده"
    _, kwargs = mock_completion.call_args
    assert kwargs["model"] == "groq/qwen/qwen3.6-27b"
    assert kwargs["timeout"] == config.OCR_REQUEST_TIMEOUT_SECONDS
    # اولین آیتم content باید پرامپت متنی و دومی تصویر base64 باشد
    content = kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
async def test_gemini_vision_uses_configured_model(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["gemini"])
    monkeypatch.setattr(config, "OCR_GEMINI_MODEL", "gemini/gemini-2.5-flash")

    fake_choice = SimpleNamespace(message=SimpleNamespace(content="متن تشخیص‌داده‌شده با جمینای"))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.text == "متن تشخیص‌داده‌شده با جمینای"
    assert result.provider == "gemini"
    _, kwargs = mock_completion.call_args
    assert kwargs["model"] == "gemini/gemini-2.5-flash"
    assert kwargs["timeout"] == config.OCR_REQUEST_TIMEOUT_SECONDS
    content = kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
async def test_gemini_vision_not_configured_is_skipped_silently(monkeypatch):
    """gemini بدون GEMINI_API_KEY باید مثل بقیه‌ی لایه‌ها بی‌سروصدا رد بشه،
    نه این‌که کل زنجیره رو بشکنه."""
    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["gemini", "groq_vision"])

    fake_choice = SimpleNamespace(message=SimpleNamespace(content="از گروک"))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    result = await ocr_service.extract_text(b"fake-image-bytes")

    assert result.provider == "groq_vision"
    mock_completion.assert_awaited_once()  # فقط یه بار — لایه‌ی gemini اصلاً API صدا نزد



@pytest.mark.asyncio
async def test_extract_text_enforces_total_chain_deadline(monkeypatch):
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["slow_provider"])
    monkeypatch.setattr(config, "OCR_CHAIN_TIMEOUT_SECONDS", 0.01)

    async def slow_provider(_image_bytes):
        await asyncio.sleep(1)
        return "متن هرگز نباید برگردد"

    monkeypatch.setitem(ocr_service._PROVIDER_FUNCS, "slow_provider", slow_provider)

    with pytest.raises(ocr_service.OcrProviderError, match="مهلت زمانی") as exc_info:
        await ocr_service.extract_text(b"fake-image-bytes")

    assert isinstance(exc_info.value.__cause__, TimeoutError)


# --- تمایز خطای واقعی provider از «واقعاً متنی نبود» ---

@pytest.mark.asyncio
async def test_extract_text_raises_provider_error_when_only_configured_layer_fails(monkeypatch):
    """تفاوت کلیدی با test_extract_text_returns_empty_result_when_all_configured_providers_find_nothing:
    آنجا Google بدون خطا خالی برمی‌گشت (واقعاً متنی نبود)؛ اینجا Google با خطای
    واقعی مواجه می‌شود — نتیجه باید OcrProviderError باشد، نه یک OcrResult
    خالیِ به‌ظاهر معتبر."""
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google"])
    _FakeAsyncClient._next_exception = RuntimeError("network boom")

    with pytest.raises(ocr_service.OcrProviderError):
        await ocr_service.extract_text(b"fake-image-bytes")


@pytest.mark.asyncio
async def test_extract_text_provider_error_takes_precedence_even_if_later_layer_also_empty(monkeypatch):
    """اگر لایه‌ی اول خطای واقعی بدهد و لایه‌ی دوم (پیکربندی‌شده) بدون خطا ولی
    خالی برگرداند، نتیجه‌ی نهایی همچنان باید OcrProviderError باشد — چون حداقل
    یک لایه خطای واقعی داشته، نمی‌توان با اطمینان گفت «واقعاً متنی نبود»."""
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["google", "groq_vision"])

    _FakeAsyncClient._next_exception = RuntimeError("google network boom")
    fake_choice = SimpleNamespace(message=SimpleNamespace(content=""))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    with pytest.raises(ocr_service.OcrProviderError):
        await ocr_service.extract_text(b"fake-image-bytes")


@pytest.mark.asyncio
async def test_is_configured_true_when_any_single_key_present(monkeypatch):
    assert ocr_service.is_configured() is False  # فیکسچر پیش‌فرض: هیچ کلیدی نیست

    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")
    assert ocr_service.is_configured() is True


@pytest.mark.asyncio
async def test_is_configured_true_when_only_gemini_key_present(monkeypatch):
    assert ocr_service.is_configured() is False  # فیکسچر پیش‌فرض: هیچ کلیدی نیست

    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-gemini-key")
    assert ocr_service.is_configured() is True


# --- test_all_providers (دکمه‌ی «🩺 تست سرویس‌ها الان» تو پنل ادمین) ---

@pytest.mark.asyncio
async def test_test_all_providers_checks_every_provider_independently(monkeypatch):
    """رگرسیون: برخلاف extract_text که با اولین موفقیت متوقف می‌شه، این
    تابع باید *همه‌ی ۴* provider رو جدا صدا بزنه — پیکربندی‌نشده‌ها None
    (نه False)، موفق‌ها True، شکست‌خورده‌ها False با پیام واقعی."""
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")
    # azure و gemini پیکربندی‌نشده می‌مونن (فیکسچر پیش‌فرض)

    _FakeAsyncClient._next_response = _FakeResponse(
        {"responses": [{"fullTextAnnotation": {"text": "متن تست"}}]}
    )
    fake_choice = SimpleNamespace(message=SimpleNamespace(content="متن تست"))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    results = await ocr_service.test_all_providers()

    results_by_name = {name: (ok, msg) for name, ok, msg in results}
    assert results_by_name["google"] == (True, "OK")
    assert results_by_name["groq_vision"] == (True, "OK")
    assert results_by_name["azure"][0] is None
    assert results_by_name["gemini"][0] is None
    assert len(results) == 4  # هر ۴ provider، نه فقط اولی که موفق شد


@pytest.mark.asyncio
async def test_test_all_providers_one_failure_does_not_stop_the_rest(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_VISION_API_KEY", "fake-google-key")
    monkeypatch.setattr(config, "GROQ_API_KEY", "fake-groq-key")

    _FakeAsyncClient._next_response = _FakeResponse({}, status_code=401, reason_phrase="Unauthorized")
    fake_choice = SimpleNamespace(message=SimpleNamespace(content="متن تست"))
    mock_completion = AsyncMock(return_value=SimpleNamespace(choices=[fake_choice]))
    monkeypatch.setattr(ocr_service, "litellm", SimpleNamespace(acompletion=mock_completion))

    results = await ocr_service.test_all_providers()

    results_by_name = {name: (ok, msg) for name, ok, msg in results}
    assert results_by_name["google"][0] is False
    assert "401" in results_by_name["google"][1]
    assert results_by_name["groq_vision"] == (True, "OK")  # علی‌رغم شکست google


def test_ocr_retry_policy_rejects_ambiguous_network_and_server_errors():
    assert ocr_service._is_retryable(httpx.ReadError("connection reset")) is False
    assert ocr_service._is_retryable(httpx.ReadTimeout("read timed out")) is False
    assert ocr_service._is_retryable(httpx.WriteError("connection dropped")) is False
    assert ocr_service._is_retryable(httpx.ConnectError("connection refused")) is True

    request = httpx.Request("POST", "https://provider.example/vision")
    rate_limited = httpx.Response(429, request=request)
    server_error = httpx.Response(503, request=request)
    assert ocr_service._is_retryable(
        httpx.HTTPStatusError("rate limited", request=request, response=rate_limited)
    ) is True
    assert ocr_service._is_retryable(
        httpx.HTTPStatusError("server unavailable", request=request, response=server_error)
    ) is False


@pytest.mark.asyncio
async def test_ocr_retry_does_not_replay_post_after_read_error(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(ocr_service.asyncio, "sleep", sleep)
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        raise httpx.ReadError("connection reset after upload")

    with pytest.raises(httpx.ReadError):
        await ocr_service._with_retry("read-error", operation)

    assert calls == 1
    sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_ocr_retry_honors_provider_retry_after(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(ocr_service.asyncio, "sleep", sleep)
    request = httpx.Request("POST", "https://provider.example/vision")
    response = httpx.Response(429, request=request, headers={"Retry-After": "3"})
    error = httpx.HTTPStatusError("rate limited", request=request, response=response)
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise error
        return "ok"

    assert await ocr_service._with_retry("rate-limit", operation) == "ok"
    assert calls == 2
    sleep.assert_awaited_once_with(3.0)
