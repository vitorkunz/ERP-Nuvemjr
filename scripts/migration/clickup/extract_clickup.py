"""Budget-aware ClickUp API v2 extractor and offline normalizer for Odoo 20 migration."""

import argparse
import csv
from datetime import datetime, timezone
import json
import os
import sys
import time

import requests

BASE_URL = "https://api.clickup.com/api/v2"
DEFAULT_TEAM_ID = "90171038512"
DEFAULT_STAGING_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "staging")


class BudgetExceededError(RuntimeError):
    """Raised when an API request would exceed the configured call budget."""


class ClickUpClient:
    """HTTP client for ClickUp API v2 with persistent disk cache and call budget tracking."""

    def __init__(self, token, staging_dir, max_calls=40, use_cache=True):
        self.token = token
        self.staging_dir = staging_dir
        self.raw_dir = os.path.join(staging_dir, "raw")
        self.budget_path = os.path.join(staging_dir, "call_budget.json")
        self.max_calls = max_calls
        self.use_cache = use_cache
        os.makedirs(self.raw_dir, exist_ok=True)
        self.budget = self._load_budget()

    def _load_budget(self):
        if os.path.isfile(self.budget_path):
            with open(self.budget_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        return {"calls_used": 0, "history": []}

    def _save_budget(self):
        with open(self.budget_path, "w", encoding="utf-8") as fh:
            json.dump(self.budget, fh, indent=2, ensure_ascii=False)

    def get(self, path, cache_key, params=None):
        """Fetch endpoint returning cached JSON when available or spending 1 budgeted API call."""
        cache_path = os.path.join(self.raw_dir, f"{cache_key}.json")
        if self.use_cache and os.path.isfile(cache_path):
            with open(cache_path, "r", encoding="utf-8") as fh:
                return json.load(fh)

        if not self.token:
            raise RuntimeError(
                "CLICKUP_API_TOKEN is not set in environment and cached file was not found."
            )

        if self.budget["calls_used"] >= self.max_calls:
            raise BudgetExceededError(
                f"Call budget reached ({self.budget['calls_used']}/{self.max_calls}). "
                f"Blocked request to {path}."
            )

        url = f"{BASE_URL}{path}"
        headers = {"Authorization": self.token}

        for attempt in range(2):
            self.budget["calls_used"] += 1
            self.budget["history"].append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "path": path,
                    "params": params or {},
                    "cache_key": cache_key,
                }
            )
            self._save_budget()

            resp = requests.get(url, headers=headers, params=params, timeout=30)
            if resp.status_code == 429 and attempt == 0:
                if self.budget["calls_used"] >= self.max_calls:
                    raise BudgetExceededError(
                        f"HTTP 429 received and call budget reached ({self.budget['calls_used']}/{self.max_calls})."
                    )
                reset_ts = resp.headers.get("X-RateLimit-Reset")
                wait_sec = 5
                if reset_ts:
                    try:
                        wait_sec = max(1, min(65, int(float(reset_ts) - time.time()) + 1))
                    except ValueError:
                        wait_sec = 5
                print(f"[RATE LIMIT] HTTP 429 on {path}. Waiting {wait_sec}s before retry...")
                time.sleep(wait_sec)
                continue

            if resp.status_code >= 400:
                raise RuntimeError(
                    f"ClickUp API error {resp.status_code} on {path}: {resp.text[:500]}"
                )

            data = resp.json()
            with open(cache_path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
            return data

        raise RuntimeError(f"Failed to fetch {path} after rate-limit retry.")


def _ms_to_iso(value):
    if value in (None, "", 0, "0"):
        return None
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return str(value)
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat()


def _ms_to_date(value):
    iso = _ms_to_iso(value)
    return iso[:10] if iso else None


def resolve_custom_field(cf):
    """Resolve a ClickUp custom field dict into a human-readable value."""
    ftype = cf.get("type")
    raw_val = cf.get("value")
    if raw_val is None:
        return None

    type_config = cf.get("type_config") or {}

    if ftype == "drop_down":
        options = type_config.get("options") or []
        for opt in options:
            if opt.get("orderindex") == raw_val or opt.get("id") == raw_val:
                return opt.get("name")
        return raw_val

    if ftype == "labels":
        options = {opt.get("id"): opt.get("label") or opt.get("name") for opt in (type_config.get("options") or [])}
        if isinstance(raw_val, list):
            return [options.get(item, item) for item in raw_val]
        return raw_val

    if ftype in ("currency", "number"):
        try:
            return float(raw_val)
        except (TypeError, ValueError):
            return raw_val

    if ftype == "date":
        return _ms_to_date(raw_val)

    if ftype == "users" and isinstance(raw_val, list):
        return [u.get("email") or u.get("username") for u in raw_val if isinstance(u, dict)]

    return raw_val


def _normalize_task_common(task):
    custom_fields = {}
    for cf in task.get("custom_fields") or []:
        cf_name = cf.get("name")
        if not cf_name:
            continue
        val = resolve_custom_field(cf)
        if val not in (None, "", []):
            custom_fields[cf_name] = val

    assignees = []
    for user in task.get("assignees") or []:
        assignees.append(
            {
                "id": str(user.get("id", "")),
                "username": user.get("username") or "",
                "email": (user.get("email") or "").strip().lower(),
            }
        )

    status_obj = task.get("status") or {}
    priority_obj = task.get("priority") or {}
    list_obj = task.get("list") or {}
    folder_obj = task.get("folder") or {}
    space_obj = task.get("space") or {}

    return {
        "id": str(task.get("id")),
        "name": (task.get("name") or "").strip(),
        "description": task.get("text_content") or task.get("description") or "",
        "status": (status_obj.get("status") or "").strip(),
        "status_type": status_obj.get("type") or "",
        "priority": priority_obj.get("priority") if isinstance(priority_obj, dict) else None,
        "tags": [t.get("name") for t in (task.get("tags") or []) if t.get("name")],
        "assignees": assignees,
        "due_date": _ms_to_date(task.get("due_date")),
        "start_date": _ms_to_date(task.get("start_date")),
        "date_created": _ms_to_iso(task.get("date_created")),
        "date_updated": _ms_to_iso(task.get("date_updated")),
        "time_estimate_hours": round((task.get("time_estimate") or 0) / 3600000.0, 2)
        if task.get("time_estimate")
        else 0.0,
        "parent_id": str(task["parent"]) if task.get("parent") else None,
        "url": task.get("url") or "",
        "space_id": str(space_obj.get("id", "")),
        "folder_id": str(folder_obj.get("id", "")) if not folder_obj.get("hidden") else "",
        "folder_name": folder_obj.get("name") if not folder_obj.get("hidden") else "",
        "list_id": str(list_obj.get("id", "")),
        "list_name": list_obj.get("name") or "",
        "custom_fields": custom_fields,
    }


def _load_json_if_exists(path):
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return None


def _read_csv_tasks(csv_dir):
    """Fallback normalizer for ClickUp CSV exports placed under input_csv/."""
    tasks = []
    for fname in sorted(os.listdir(csv_dir)):
        if not fname.lower().endswith(".csv"):
            continue
        fpath = os.path.join(csv_dir, fname)
        with open(fpath, "r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for idx, row in enumerate(reader, start=1):
                task_id = row.get("Task ID") or row.get("ID") or f"csv_{fname}_{idx}"
                name = row.get("Task Name") or row.get("Name") or ""
                if not name:
                    continue
                assignees_raw = row.get("Assignees") or ""
                assignees = [
                    {"id": "", "username": a.strip(), "email": a.strip().lower() if "@" in a else ""}
                    for a in assignees_raw.split(",")
                    if a.strip()
                ]
                tags_raw = row.get("Tags") or ""
                tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
                tasks.append(
                    {
                        "id": str(task_id),
                        "name": name.strip(),
                        "description": row.get("Task Content") or row.get("Description") or "",
                        "status": (row.get("Status") or "A Fazer").strip(),
                        "status_type": "open",
                        "priority": row.get("Priority") or None,
                        "tags": tags,
                        "assignees": assignees,
                        "due_date": (row.get("Due Date") or "")[:10] or None,
                        "start_date": (row.get("Start Date") or "")[:10] or None,
                        "date_created": row.get("Date Created") or None,
                        "date_updated": row.get("Date Updated") or None,
                        "time_estimate_hours": 0.0,
                        "parent_id": row.get("Parent ID") or None,
                        "url": row.get("Task URL") or "",
                        "space_id": row.get("Space ID") or "csv",
                        "folder_id": row.get("Folder ID") or "",
                        "folder_name": row.get("Folder Name") or "",
                        "list_id": row.get("List ID") or fname,
                        "list_name": row.get("List Name") or os.path.splitext(fname)[0],
                        "custom_fields": {},
                        "_source_file": fname,
                    }
                )
    return tasks


def _suggest_crm_stage(status_name):
    s = status_name.lower()
    if any(k in s for k in ("perd", "lost", "cancel", "descart", "rescis")):
        return "lost"
    if any(k in s for k in ("ganho", "won", "fechado", "assinado", "aprovado", "vendeu", "compra", "recompra")):
        return "Ganho"
    if any(k in s for k in ("proposta", "negoci", "orçamento", "orcamento")):
        return "Proposta Enviada / Negociação"
    if any(k in s for k in ("reuni", "diagn", "qualif", "contato", "agend", "follow up")):
        return "Reunião de Diagnóstico"
    return "Novo Lead"


def _suggest_task_stage(status_name):
    s = status_name.lower()
    if any(k in s for k in ("conclu", "done", "finaliz", "entreg", "complete")):
        return "Concluído"
    if any(k in s for k in ("cancel", "arquiv")):
        return "Cancelado"
    if any(k in s for k in ("validação com cliente", "validacao com cliente", "aprovação cliente", "aprovacao cliente", "revis", "review")):
        return "Aprovação Cliente"
    if any(k in s for k in ("recursos e observ", "aguard", "block", "bloq", "hold", "espera")):
        return "Aguardando"
    if any(k in s for k in ("andamento", "execu", "doing", "progress", "produ", "constru", "validação interna", "validacao interna", "validado internamente", "etapa ")):
        return "Em Execução"
    return "A Fazer"


def _suggest_custom_field_target(cf_name):
    n = cf_name.lower()
    if any(k in n for k in ("valor", "receita", "preço", "preco", "budget", "orçamento", "orcamento", "ticket")):
        return "expected_revenue"
    if any(k in n for k in ("email", "e-mail")):
        return "email_from"
    if any(k in n for k in ("tel", "whats", "fone", "cel", "phone")):
        return "phone"
    if any(k in n for k in ("empresa", "cliente", "organiza", "company")):
        return "partner_name"
    if any(k in n for k in ("contato", "responsavel", "responsável", "nome")):
        return "contact_name"
    return ""


def run_discover(args):
    token = os.environ.get("CLICKUP_API_TOKEN", "").strip()
    client = ClickUpClient(
        token=token,
        staging_dir=args.staging_dir,
        max_calls=args.max_calls,
        use_cache=not args.no_cache,
    )

    teams_resp = client.get("/team", "team")
    spaces_resp = client.get(
        f"/team/{args.team_id}/space",
        f"spaces_{args.team_id}",
        params={"archived": "false"},
    )

    teams = teams_resp.get("teams") or []
    members = []
    for team in teams:
        if str(team.get("id")) == str(args.team_id) or len(teams) == 1:
            for m in team.get("members") or []:
                user = m.get("user") or {}
                members.append(
                    {
                        "id": str(user.get("id", "")),
                        "username": user.get("username") or "",
                        "email": (user.get("email") or "").strip().lower(),
                        "role": m.get("role"),
                    }
                )

    spaces = spaces_resp.get("spaces") or []
    print(f"\n=== Workspace {args.team_id} ===")
    print(f"Membros encontrados: {len(members)}")
    for m in members:
        print(f"  - {m['username']} <{m['email']}> (id={m['id']})")

    print(f"\nSpaces ativos encontrados ({len(spaces)}):")
    print("ID | Nome | Statuses")
    print("-" * 72)
    for sp in spaces:
        statuses = ", ".join(s.get("status", "") for s in (sp.get("statuses") or []))
        print(f"{sp.get('id')} | {sp.get('name')} | {statuses}")

    print(f"\nCalls usadas ate agora: {client.budget['calls_used']}/{args.max_calls}")


def _fetch_paginated_tasks(client, team_id, space_ids, group_name, include_closed):
    all_tasks = []
    page = 0
    while True:
        params = [
            ("subtasks", "true"),
            ("include_closed", "true" if include_closed else "false"),
            ("page", str(page)),
        ]
        for sid in space_ids:
            params.append(("space_ids[]", str(sid)))
        data = client.get(
            f"/team/{team_id}/task",
            f"tasks_{group_name}_p{page}",
            params=params,
        )
        batch = data.get("tasks") or []
        all_tasks.extend(batch)
        if data.get("last_page", True) or len(batch) < 100:
            break
        page += 1
    return all_tasks


def run_extract(args):
    token = os.environ.get("CLICKUP_API_TOKEN", "").strip()
    client = ClickUpClient(
        token=token,
        staging_dir=args.staging_dir,
        max_calls=args.max_calls,
        use_cache=not args.no_cache,
    )

    crm_ids = [s.strip() for s in args.crm_space_ids if s.strip()]
    project_ids = [s.strip() for s in args.project_space_ids if s.strip()]
    if not crm_ids and not project_ids:
        raise ValueError("Informe ao menos --crm-space-ids ou --project-space-ids.")

    # Ensure spaces metadata is cached
    client.get("/team", "team")
    client.get(
        f"/team/{args.team_id}/space",
        f"spaces_{args.team_id}",
        params={"archived": "false"},
    )

    all_space_ids = list(dict.fromkeys(crm_ids + project_ids))
    for sid in all_space_ids:
        client.get(f"/space/{sid}/folder", f"folders_{sid}", params={"archived": "false"})
        client.get(f"/space/{sid}/list", f"lists_{sid}", params={"archived": "false"})

    if crm_ids:
        _fetch_paginated_tasks(
            client, args.team_id, crm_ids, "crm", include_closed=args.crm_include_closed
        )
    if project_ids:
        _fetch_paginated_tasks(
            client, args.team_id, project_ids, "projects", include_closed=False
        )

    meta = {
        "team_id": args.team_id,
        "crm_space_ids": crm_ids,
        "project_space_ids": project_ids,
        "crm_include_closed": bool(args.crm_include_closed),
        "extracted_at": datetime.now(timezone.utc).isoformat(),
    }
    with open(os.path.join(args.staging_dir, "extract_meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2, ensure_ascii=False)

    run_normalize(args)


def _collect_raw_tasks(raw_dir, prefix):
    tasks = []
    seen = set()
    page = 0
    while True:
        path = os.path.join(raw_dir, f"tasks_{prefix}_p{page}.json")
        if not os.path.isfile(path):
            break
        data = _load_json_if_exists(path) or {}
        for t in data.get("tasks") or []:
            tid = str(t.get("id"))
            if tid not in seen:
                seen.add(tid)
                tasks.append(t)
        page += 1
    return tasks


def run_normalize(args):
    staging_dir = args.staging_dir
    raw_dir = os.path.join(staging_dir, "raw")
    os.makedirs(staging_dir, exist_ok=True)

    meta = _load_json_if_exists(os.path.join(staging_dir, "extract_meta.json")) or {}
    team_id = getattr(args, "team_id", None) or meta.get("team_id") or DEFAULT_TEAM_ID
    crm_ids = getattr(args, "crm_space_ids", None) or meta.get("crm_space_ids") or []
    project_ids = getattr(args, "project_space_ids", None) or meta.get("project_space_ids") or []

    team_data = _load_json_if_exists(os.path.join(raw_dir, "team.json")) or {}
    spaces_data = _load_json_if_exists(os.path.join(raw_dir, f"spaces_{team_id}.json")) or {}
    budget_data = _load_json_if_exists(os.path.join(staging_dir, "call_budget.json")) or {"calls_used": 0}

    members = {}
    for team in team_data.get("teams") or []:
        for m in team.get("members") or []:
            u = m.get("user") or {}
            email = (u.get("email") or "").strip().lower()
            username = (u.get("username") or "").strip()
            if email or username:
                members[email or username] = {"id": str(u.get("id", "")), "username": username, "email": email}

    spaces_by_id = {str(sp.get("id")): sp.get("name") for sp in (spaces_data.get("spaces") or [])}

    from_csv_dir = getattr(args, "from_csv_dir", None)
    if from_csv_dir:
        csv_tasks = _read_csv_tasks(from_csv_dir)
        crm_tasks_norm = [t for t in csv_tasks if "crm" in (t.get("_source_file") or "").lower()]
        proj_tasks_norm = [t for t in csv_tasks if "crm" not in (t.get("_source_file") or "").lower()]
    else:
        crm_tasks_norm = [_normalize_task_common(t) for t in _collect_raw_tasks(raw_dir, "crm")]
        proj_tasks_norm = [_normalize_task_common(t) for t in _collect_raw_tasks(raw_dir, "projects")]

    crm_folder_filter = {f.strip().lower() for f in (getattr(args, "crm_folder_names", None) or []) if f.strip()}
    proj_folder_filter = {f.strip().lower() for f in (getattr(args, "project_folder_names", None) or []) if f.strip()}
    exclude_lists = {l.strip().lower() for l in (getattr(args, "exclude_list_names", None) or []) if l.strip()}
    project_group_by = getattr(args, "project_group_by", "folder") or "folder"

    if crm_folder_filter:
        crm_tasks_norm = [
            t for t in crm_tasks_norm if (t.get("folder_name") or "").strip().lower() in crm_folder_filter
        ]
    if exclude_lists:
        crm_tasks_norm = [
            t for t in crm_tasks_norm if (t.get("list_name") or "").strip().lower() not in exclude_lists
        ]
        proj_tasks_norm = [
            t for t in proj_tasks_norm if (t.get("list_name") or "").strip().lower() not in exclude_lists
        ]
    if proj_folder_filter:
        proj_tasks_norm = [
            t for t in proj_tasks_norm if (t.get("folder_name") or "").strip().lower() in proj_folder_filter
        ]

    # Build projects catalog from Folders/Lists + tasks
    projects_map = {}
    for sid in project_ids:
        folders_doc = _load_json_if_exists(os.path.join(raw_dir, f"folders_{sid}.json")) or {}
        lists_doc = _load_json_if_exists(os.path.join(raw_dir, f"lists_{sid}.json")) or {}

        for folder in folders_doc.get("folders") or []:
            fid = str(folder.get("id"))
            fname = (folder.get("name") or f"Projeto {fid}").strip()
            if proj_folder_filter and fname.lower() not in proj_folder_filter:
                continue
            if project_group_by == "list":
                for lst in folder.get("lists") or []:
                    lid = str(lst.get("id"))
                    lname = (lst.get("name") or f"Projeto {lid}").strip()
                    if lname.lower() in exclude_lists:
                        continue
                    projects_map[f"list:{lid}"] = {
                        "external_key": f"list_{lid}",
                        "name": lname,
                        "folder_name": fname,
                        "space_id": str(sid),
                        "space_name": spaces_by_id.get(str(sid), ""),
                        "source_type": "list",
                        "list_ids": [lid],
                        "tasks": [],
                    }
            else:
                projects_map[f"folder:{fid}"] = {
                    "external_key": f"folder_{fid}",
                    "name": fname,
                    "space_id": str(sid),
                    "space_name": spaces_by_id.get(str(sid), ""),
                    "source_type": "folder",
                    "list_ids": [
                        str(lst.get("id"))
                        for lst in (folder.get("lists") or [])
                        if lst.get("id") and (lst.get("name") or "").strip().lower() not in exclude_lists
                    ],
                    "tasks": [],
                }
        if not proj_folder_filter:
            for lst in lists_doc.get("lists") or []:
                lid = str(lst.get("id"))
                lname = (lst.get("name") or f"Projeto {lid}").strip()
                if lname.lower() in exclude_lists:
                    continue
                projects_map[f"list:{lid}"] = {
                    "external_key": f"list_{lid}",
                    "name": lname,
                    "space_id": str(sid),
                    "space_name": spaces_by_id.get(str(sid), ""),
                    "source_type": "list",
                    "list_ids": [lid],
                    "tasks": [],
                }

    list_to_proj_key = {}
    for pkey, pdata in projects_map.items():
        for lid in pdata["list_ids"]:
            list_to_proj_key[lid] = pkey

    for t in proj_tasks_norm:
        fid = t.get("folder_id")
        lid = t.get("list_id")
        pkey = None
        if project_group_by == "folder" and fid and f"folder:{fid}" in projects_map:
            pkey = f"folder:{fid}"
        elif lid and lid in list_to_proj_key:
            pkey = list_to_proj_key[lid]
        elif lid:
            pkey = f"list:{lid}"
            projects_map[pkey] = {
                "external_key": f"list_{lid}",
                "name": t.get("list_name") or t.get("folder_name") or f"Projeto {lid}",
                "folder_name": t.get("folder_name") or "",
                "space_id": t.get("space_id", ""),
                "space_name": spaces_by_id.get(t.get("space_id", ""), ""),
                "source_type": "list",
                "list_ids": [lid],
                "tasks": [],
            }
            list_to_proj_key[lid] = pkey
        if pkey:
            projects_map[pkey]["tasks"].append(t)

    # Keep only projects that have tasks or came from active folders/lists
    normalized_projects = list(projects_map.values())

    # Collect distinct statuses, custom fields and users for mapping template
    crm_statuses = sorted({t["status"] for t in crm_tasks_norm if t.get("status")})
    crm_custom_fields = sorted({cf for t in crm_tasks_norm for cf in (t.get("custom_fields") or {}).keys()})
    task_statuses = sorted({t["status"] for t in proj_tasks_norm if t.get("status")})
    seen_emails = set(members.keys())
    for t in crm_tasks_norm + proj_tasks_norm:
        for a in t.get("assignees") or []:
            key = a.get("email") or a.get("username")
            if key:
                seen_emails.add(key)

    mapping_template = {
        "crm_stage_map": {st: _suggest_crm_stage(st) for st in crm_statuses},
        "crm_custom_field_map": {cf: _suggest_custom_field_target(cf) for cf in crm_custom_fields},
        "project_stage_map": {"default": "Em Andamento"},
        "task_stage_map": {st: _suggest_task_stage(st) for st in task_statuses},
        "user_map": {email: email for email in sorted(seen_emails)},
    }

    crm_out_path = os.path.join(staging_dir, "normalized_crm.json")
    proj_out_path = os.path.join(staging_dir, "normalized_projects.json")
    map_out_path = os.path.join(staging_dir, "mapping_template.json")
    report_out_path = os.path.join(staging_dir, "extraction_report.md")

    with open(crm_out_path, "w", encoding="utf-8") as fh:
        json.dump({"leads": crm_tasks_norm}, fh, indent=2, ensure_ascii=False)
    with open(proj_out_path, "w", encoding="utf-8") as fh:
        json.dump({"projects": normalized_projects}, fh, indent=2, ensure_ascii=False)
    with open(map_out_path, "w", encoding="utf-8") as fh:
        json.dump(mapping_template, fh, indent=2, ensure_ascii=False)

    total_tasks = sum(len(p["tasks"]) for p in normalized_projects)
    report_lines = [
        "# Relatório de Extração do ClickUp (CRM + Projetos)",
        "",
        f"- **Team ID:** `{team_id}`",
        f"- **Calls API utilizadas:** `{budget_data.get('calls_used', 0)}`",
        f"- **CRM Spaces:** `{', '.join(crm_ids) or 'N/A'}` — **{len(crm_tasks_norm)}** leads abertos",
        f"- **Projetos Spaces:** `{', '.join(project_ids) or 'N/A'}` — **{len(normalized_projects)}** projetos, **{total_tasks}** tarefas/subtarefas",
        "",
        "## Status de CRM encontrados",
        *(f"- `{st}` -> `{mapping_template['crm_stage_map'][st]}`" for st in crm_statuses),
        "",
        "## Custom Fields de CRM encontrados",
        *(
            f"- `{cf}` -> `{mapping_template['crm_custom_field_map'][cf] or '(nao mapeado / ir para notas)'}`"
            for cf in crm_custom_fields
        ),
        "",
        "## Status de Tarefas encontrados",
        *(f"- `{st}` -> `{mapping_template['task_stage_map'][st]}`" for st in task_statuses),
        "",
    ]
    with open(report_out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(report_lines))

    print(f"[NORMALIZE OK] Leads CRM: {len(crm_tasks_norm)} | Projetos: {len(normalized_projects)} | Tarefas: {total_tasks}")
    print(f"[FILES] {crm_out_path}")
    print(f"[FILES] {proj_out_path}")
    print(f"[FILES] {map_out_path}")
    print(f"[FILES] {report_out_path}")


def build_parser():
    parser = argparse.ArgumentParser(description="Budget-aware ClickUp extractor for Odoo 20 migration.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_disc = subparsers.add_parser("discover", help="Fetch workspace members and active Spaces (2 calls).")
    p_disc.add_argument("--team-id", default=DEFAULT_TEAM_ID)
    p_disc.add_argument("--staging-dir", default=DEFAULT_STAGING_DIR)
    p_disc.add_argument("--max-calls", type=int, default=5)
    p_disc.add_argument("--no-cache", action="store_true")

    p_ext = subparsers.add_parser("extract", help="Extract selected CRM and Project Spaces only.")
    p_ext.add_argument("--team-id", default=DEFAULT_TEAM_ID)
    p_ext.add_argument("--crm-space-ids", nargs="*", default=[])
    p_ext.add_argument("--project-space-ids", nargs="*", default=[])
    p_ext.add_argument("--crm-include-closed", action="store_true")
    p_ext.add_argument("--crm-folder-names", nargs="*", default=None)
    p_ext.add_argument("--project-folder-names", nargs="*", default=None)
    p_ext.add_argument("--project-group-by", choices=["folder", "list"], default="folder")
    p_ext.add_argument("--exclude-list-names", nargs="*", default=None)
    p_ext.add_argument("--staging-dir", default=DEFAULT_STAGING_DIR)
    p_ext.add_argument("--max-calls", type=int, default=40)
    p_ext.add_argument("--no-cache", action="store_true")

    p_norm = subparsers.add_parser("normalize", help="Normalize cached raw JSONs or CSVs (0 API calls).")
    p_norm.add_argument("--team-id", default=None)
    p_norm.add_argument("--crm-space-ids", nargs="*", default=None)
    p_norm.add_argument("--project-space-ids", nargs="*", default=None)
    p_norm.add_argument("--crm-folder-names", nargs="*", default=None)
    p_norm.add_argument("--project-folder-names", nargs="*", default=None)
    p_norm.add_argument("--project-group-by", choices=["folder", "list"], default="folder")
    p_norm.add_argument("--exclude-list-names", nargs="*", default=None)
    p_norm.add_argument("--staging-dir", default=DEFAULT_STAGING_DIR)
    p_norm.add_argument("--from-csv-dir", default=None)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "discover":
        run_discover(args)
    elif args.command == "extract":
        run_extract(args)
    elif args.command == "normalize":
        run_normalize(args)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        sys.exit(1)
