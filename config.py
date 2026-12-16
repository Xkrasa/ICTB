"""配置中心：从环境变量读取，python-dotenv 加载 .env。"""
import os

from dotenv import load_dotenv

load_dotenv()

APP_NAME = "AI 团播资产画布"
APP_VERSION = os.getenv("APP_VERSION", "1.2.0")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
# 服务监听（Web/桌面共用；桌面端固定 127.0.0.1）
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8001"))

# 提示词库来源请求超时 / 缓存目录
PROMPT_FETCH_TIMEOUT = float(os.getenv("PROMPT_FETCH_TIMEOUT", "15"))
PROMPT_CACHE_TTL = float(os.getenv("PROMPT_CACHE_TTL", str(12 * 3600)))
# 标准 JSON 提示词来源镜像基址（内网可替换为镜像仓库）
PROMPT_PREFETCH = os.getenv("PROMPT_PREFETCH", "true").lower() in ("true", "1", "yes")
# 测试/演示模式：跳过真实外部 AI 调用，返回本地占位产物（CI / 端到端测试 / 培训演示用）
FAKE_GENERATION = os.getenv("FAKE_GENERATION", "false").lower() in ("true", "1", "yes")
PROMPT_SOURCES_BASE_URL = os.getenv(
    "PROMPT_SOURCES_BASE_URL",
    "https://raw.githubusercontent.com/yukkcat/image-prompts/main/dist/sources",
).rstrip("/")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
# 第三方中转地址（llm-api.net），OpenAI 兼容
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://llm-api.net/v1")
# 访问控制：非空时所有 /api/* 请求需携带此 Key（Header: X-API-Key 或 Query: api_key）
API_KEY = os.getenv("API_KEY", "")
# 编辑接口模型名：中转 default 分组下 gpt-image-2 有通道（-all 后缀无通道会 503）
GPT_IMAGE_MODEL = os.getenv("GPT_IMAGE_MODEL", "gpt-image-2")
GPT_IMAGE_QUALITY = os.getenv("GPT_IMAGE_QUALITY", "medium")  # low/medium/high/auto
# 中转文档未列 thinking 参数，默认空（不传）；如确认支持可在 .env 开启
GPT_IMAGE_THINKING = os.getenv("GPT_IMAGE_THINKING", "")
GPT_IMAGE_SIZE = os.getenv("GPT_IMAGE_SIZE", "1024x1024")
# thinking + high 会很久，HTTP timeout 必须 ≥ 360s
GPT_IMAGE_TIMEOUT = float(os.getenv("GPT_IMAGE_TIMEOUT", "360"))

# ── xhub 同步兜底渠道（newapi.pro，OpenAI 兼容，llm-api 429/5xx 时自动切换）──
XHUB_API_KEY = os.getenv("XHUB_API_KEY", "")
XHUB_BASE_URL = os.getenv("XHUB_BASE_URL", "https://docs.newapi.pro")
# 同步渠道自动 failover（llm-api → xhub），默认开启
GPT_IMAGE_FAILOVER = os.getenv("GPT_IMAGE_FAILOVER", "true").lower() in ("true", "1", "yes")

# ── RunningHub（seedance 图生视频 + RH 工作流生图）──
RUNNINGHUB_API_KEY = os.getenv("RUNNINGHUB_API_KEY", "")
RUNNINGHUB_BASE_URL = os.getenv("RUNNINGHUB_BASE_URL", "https://www.runninghub.cn/openapi/v2")
RUNNINGHUB_TIMEOUT = float(os.getenv("RUNNINGHUB_TIMEOUT", "30"))
# 渠道选择：official（官方稳定版 4/8/12s）或 low_cost（低价版 10/15s）
SEEDANCE_CHANNEL = os.getenv("SEEDANCE_CHANNEL", "official")
# 视频生成轮询间隔（秒）
SEEDANCE_POLL_INTERVAL = float(os.getenv("SEEDANCE_POLL_INTERVAL", "5"))
SEEDANCE_POLL_TIMEOUT = float(os.getenv("SEEDANCE_POLL_TIMEOUT", "600"))  # 10 分钟超时
# RH 工作流生图轮询间隔（与 seedance 共享超时上限）
RH_IMAGE_POLL_INTERVAL = float(os.getenv("RH_IMAGE_POLL_INTERVAL", "5"))
RH_IMAGE_POLL_TIMEOUT = float(os.getenv("RH_IMAGE_POLL_TIMEOUT", "900"))
# RH 抠图 AI App 工作流
RH_REMOVE_BG_WORKFLOW_ID = os.getenv("RH_REMOVE_BG_WORKFLOW_ID", "1873566699474571266")
RH_REMOVE_BG_POLL_INTERVAL = float(os.getenv("RH_REMOVE_BG_POLL_INTERVAL", "5"))
RH_REMOVE_BG_POLL_TIMEOUT = float(os.getenv("RH_REMOVE_BG_POLL_TIMEOUT", "600"))
