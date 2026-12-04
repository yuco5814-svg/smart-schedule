import json
import re
from typing import Any, Dict, List, Optional

import httpx


KEYWORD_TEMPLATES = [
    (
        ["报销", "发票", "财务"],
        {
            "category": "财务",
            "base_importance": 7.0,
            "desc": "整理消费凭证并按流程提交报销申请，避免超期无法报销。",
            "subtasks": ["收集并核对电子/纸质发票", "在系统填写报销单并上传附件", "确认审批进度与打款状态"],
        },
    ),
    (
        ["答辩", "汇报", "ppt", "演示", "演讲"],
        {
            "category": "工作",
            "base_importance": 8.5,
            "desc": "完成核心内容梳理与演示文稿制作，并提前演练确保现场发挥稳定。",
            "subtasks": ["确定核心结构与关键论点", "制作并美化 PPT 页面", "完整模拟试讲并控制时间"],
        },
    ),
    (
        ["周报", "总结", "报告", "文档"],
        {
            "category": "工作",
            "base_importance": 6.5,
            "desc": "汇总阶段性进展、问题与下一步计划，按时提交书面文档。",
            "subtasks": ["整理本周已完成事项与数据", "列出待解决问题与下阶段计划", "检查排版错别字并发送"],
        },
    ),
    (
        ["论文", "作业", "考试", "复习", "实验", "课题"],
        {
            "category": "学习",
            "base_importance": 8.0,
            "desc": "按阶段推进学习或科研任务，提前预留核对与修改时间。",
            "subtasks": ["梳理核心资料与提纲", "集中完成主体内容或练习", "复查细节并按要求格式提交"],
        },
    ),
    (
        ["体检", "医院", "牙医", "看病", "复查", "挂号", "拿药"],
        {
            "category": "健康",
            "base_importance": 8.5,
            "desc": "提前预约并做好就诊前准备，按时完成健康检查或治疗。",
            "subtasks": ["确认预约时间与医院科室", "检查是否需空腹并带好身份证/医保卡", "按时前往并保存检查报告"],
        },
    ),
    (
        ["房租", "水电", "信用卡", "还款", "续费", "缴费", "账单", "税"],
        {
            "category": "财务",
            "base_importance": 8.0,
            "desc": "在截止前核对账单金额并完成支付，避免产生逾期费用或影响信用。",
            "subtasks": ["核对具体应缴金额与账户余额", "完成转账或线上缴费", "截图保存缴费凭证"],
        },
    ),
    (
        ["面试", "简历", "笔试", "求职"],
        {
            "category": "工作",
            "base_importance": 9.0,
            "desc": "针对目标岗位充分准备材料与常见问答，以最佳状态应试。",
            "subtasks": ["梳理项目经历与岗位匹配点", "准备自我介绍与高频问题回答", "确认时间地点/测试网络与设备"],
        },
    ),
    (
        ["买", "采购", "快递", "寄", "退货", "取件"],
        {
            "category": "生活",
            "base_importance": 4.5,
            "desc": "及时处理物品采买或寄收事宜，避免错过优惠或退换时效。",
            "subtasks": ["确认具体型号、数量或单号", "完成下单或联系快递处理", "确认收货/物流状态"],
        },
    ),
    (
        ["生日", "礼物", "聚餐", "约", "见", "拜访", "电话"],
        {
            "category": "社交",
            "base_importance": 6.5,
            "desc": "提前确认时间与安排，维护重要人际关系。",
            "subtasks": ["确认对方时间与具体地点", "提前准备礼物或相关事项", "出发前再次确认提醒"],
        },
    ),
    (
        ["护照", "签证", "身份证", "证件", "合同", "签字", "盖章"],
        {
            "category": "工作",
            "base_importance": 8.5,
            "desc": "准备齐全所需材料并按时办理重要证件或签约流程。",
            "subtasks": ["核对所需材料清单与原件", "确认办理时间或签约条款", "完成办理并妥善归档"],
        },
    ),
]


def quick_estimate_importance(text: str) -> tuple[float, str]:
    lower = text.lower()
    for keywords, tpl in KEYWORD_TEMPLATES:
        if any(k in lower for k in keywords):
            return tpl["base_importance"], tpl["category"]
    return 5.0, "日常"


def fallback_complete_intent(raw_input: str, deadline: str = "") -> Dict[str, Any]:
    text = raw_input.strip()
    lower = text.lower()
    for keywords, tpl in KEYWORD_TEMPLATES:
        if any(k in lower for k in keywords):
            title = text if len(text) >= 6 else f"完成「{text}」相关事项"
            return {
                "title": title,
                "description": tpl["desc"],
                "category": tpl["category"],
                "base_importance": tpl["base_importance"],
                "subtasks": [{"text": s, "done": False} for s in tpl["subtasks"]],
                "source": "rule_fallback",
                "hint": "未连接本地 Ollama，已通过内置规则智能补全（启动 Ollama 后将自动升级为大模型深度理解）",
            }

    title = text if len(text) >= 6 else f"完成：{text}"
    return {
        "title": title,
        "description": f"在截止时间前有序推进并完成「{text}」，提前预留检查时间。",
        "category": "日常",
        "base_importance": 5.5,
        "subtasks": [
            {"text": f"明确「{text}」的具体要求与准备材料", "done": False},
            {"text": f"执行核心任务：{text}", "done": False},
            {"text": "复查结果并确认收尾", "done": False},
        ],
        "source": "rule_fallback",
        "hint": "未连接本地 Ollama，已通过内置规则智能补全（启动 Ollama 后将自动升级为大模型深度理解）",
    }


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            return json.loads(match.group(0))
        except Exception:
            return None
    return None


async def check_ollama_status(ollama_url: str, model: str) -> Dict[str, Any]:
    url = ollama_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{url}/api/tags")
            if resp.status_code == 200:
                data = resp.json()
                models = [m.get("name", "") for m in data.get("models", [])]
                has_target = any(
                    m == model or m.startswith(model.split(":")[0]) for m in models
                )
                return {
                    "online": True,
                    "models": models,
                    "configured_model": model,
                    "has_configured_model": has_target,
                }
    except Exception as e:
        return {
            "online": False,
            "models": [],
            "configured_model": model,
            "has_configured_model": False,
            "error": str(e),
        }
    return {
        "online": False,
        "models": [],
        "configured_model": model,
        "has_configured_model": False,
    }


def _parse_ai_payload(content: str, raw_text: str, source: str, hint: str) -> Optional[Dict[str, Any]]:
    parsed = _extract_json(content)
    if parsed and parsed.get("title"):
        raw_subs = parsed.get("subtasks") or []
        subtasks: List[Dict[str, Any]] = []
        for s in raw_subs[:5]:
            if isinstance(s, str) and s.strip():
                subtasks.append({"text": s.strip(), "done": False})
            elif isinstance(s, dict) and s.get("text"):
                subtasks.append({"text": str(s["text"]).strip(), "done": False})
        imp = float(parsed.get("base_importance", 5.5))
        imp = round(max(1.0, min(10.0, imp)), 1)
        return {
            "title": str(parsed.get("title", raw_text)).strip(),
            "description": str(parsed.get("description", "")).strip(),
            "category": str(parsed.get("category", "日常")).strip() or "日常",
            "base_importance": imp,
            "subtasks": subtasks,
            "source": source,
            "hint": hint,
        }
    return None


def _build_intent_prompt(text: str, deadline: str) -> str:
    return (
        "你是一个极简、高情商的个人行程助理。用户只输入了非常简短的待办想法，请你结合常识补全他真实想做的事。\n"
        f"用户简短输入：{text}\n"
        f"截止时间：{deadline or '未指定'}\n\n"
        "请严格输出一个 JSON 对象，不要包含任何额外解释或 markdown 标记，字段如下：\n"
        '{\n'
        '  "title": "清晰具体的任务标题（不超过18个汉字）",\n'
        '  "description": "推测用户真实想达成的目标与注意事项（不超过45个汉字）",\n'
        '  "category": "从 工作/学习/生活/健康/财务/社交/日常 中选一个",\n'
        '  "base_importance": 1到10之间的小数（如 7.5，越关键越影响后果分越高）,\n'
        '  "subtasks": ["具体可执行步骤1", "具体可执行步骤2", "具体可执行步骤3"]\n'
        "}"
    )


async def complete_intent_with_openai_api(
    raw_input: str,
    deadline: str,
    api_base_url: str,
    api_key: str,
    model: str,
) -> Dict[str, Any]:
    text = raw_input.strip()
    if not text:
        return fallback_complete_intent("未命名任务", deadline)
    if not api_key.strip():
        fb = fallback_complete_intent(text, deadline)
        fb["hint"] = "尚未填写云端 API Key（请在右上角 ⚙️ 设置中填写），当前使用内置规则补全"
        return fb

    base = api_base_url.strip().rstrip("/")
    endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    prompt = _build_intent_prompt(text, deadline)

    try:
        timeout = httpx.Timeout(connect=6.0, read=25.0, write=8.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {api_key.strip()}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model.strip() or "deepseek-chat",
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.4,
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                parsed = _parse_ai_payload(
                    content, text, source="cloud_api", hint=f"已由云端模型 {model} 智能补全真实意图"
                )
                if parsed:
                    return parsed
                err_msg = "模型返回格式解析失败"
            else:
                err_msg = f"API 返回 HTTP {resp.status_code}"
    except Exception as e:
        err_msg = str(e)

    fb = fallback_complete_intent(text, deadline)
    fb["hint"] = f"云端 API 调用失败（{err_msg}），已自动降级为内置规则补全"
    return fb


async def complete_intent_with_ollama(
    raw_input: str,
    deadline: str,
    ollama_url: str,
    model: str,
) -> Dict[str, Any]:
    text = raw_input.strip()
    if not text:
        return fallback_complete_intent("未命名任务", deadline)

    prompt = _build_intent_prompt(text, deadline)

    url = ollama_url.rstrip("/")
    try:
        timeout = httpx.Timeout(connect=2.0, read=25.0, write=5.0, pool=2.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{url}/api/chat",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "format": "json",
                    "stream": False,
                    "options": {"temperature": 0.4},
                },
            )
            if resp.status_code == 200:
                payload = resp.json()
                content = payload.get("message", {}).get("content", "")
                parsed = _parse_ai_payload(
                    content, text, source="ollama", hint=f"已由本地模型 {model} 智能补全真实意图"
                )
                if parsed:
                    return parsed
    except Exception:
        pass

    return fallback_complete_intent(text, deadline)


async def complete_intent(raw_input: str, deadline: str, settings: Dict[str, str]) -> Dict[str, Any]:
    provider = settings.get("ai_provider", "api").strip().lower()
    if provider == "api":
        return await complete_intent_with_openai_api(
            raw_input=raw_input,
            deadline=deadline,
            api_base_url=settings.get("api_base_url", "https://api.deepseek.com/v1"),
            api_key=settings.get("api_key", ""),
            model=settings.get("api_model", "deepseek-chat"),
        )
    return await complete_intent_with_ollama(
        raw_input=raw_input,
        deadline=deadline,
        ollama_url=settings.get("ollama_url", "http://localhost:11434"),
        model=settings.get("ollama_model", "qwen2.5:3b"),
    )
