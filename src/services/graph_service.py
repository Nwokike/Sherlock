"""GraphService — Identity Relationship Graph mapping using NetworkX.

Constructs an interactive identity cluster graph linking targets,
claimed social accounts, and shared evidence (emails, phone numbers,
full names, bio links, and cross-platform handles).
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from jinja2 import BaseLoader, Environment, TemplateNotFound

logger = logging.getLogger(__name__)

_NETWORKX_AVAILABLE = False
try:
    import networkx as nx
    from networkx.readwrite.json_graph import cytoscape_data, node_link_data

    _NETWORKX_AVAILABLE = True
except ImportError as err:
    logger.warning("networkx not available: %s", err)
    nx = None
    cytoscape_data = None
    node_link_data = None


# Brand colors for graph visualization nodes
COLOR_TARGET = "#D4AF37"  # Gold
COLOR_ACCOUNT = "#50FA7B"  # Green
COLOR_EMAIL = "#61AFEF"  # Blue
COLOR_PHONE = "#FFB86C"  # Orange
COLOR_NAME = "#BD93F9"  # Purple
COLOR_LINK = "#8BE9FD"  # Cyan


def build_identity_graph(
    username: str,
    found_accounts: list,
    enrichments: dict | None = None,
    email_results: list | None = None,
) -> Any | None:
    """Build a NetworkX Graph modeling the identity network for a target.

    Connects:
    - Target node (`target:<username>`)
    - Account nodes (`acc:<site_name>`) with URL and status
    - Shared evidence nodes:
        - `email:<address>` (from UserScanner or socid enrichment)
        - `phone:<number>` (from recovery data)
        - `name:<fullname>` (from disclosed profile name)
        - `link:<url>` (from bio website links)
    """
    if not _NETWORKX_AVAILABLE or nx is None:
        return None

    G = nx.Graph()
    enrichments = enrichments or {}
    email_results = email_results or []

    # 1. Add root target node
    target_id = f"target:{username}"
    G.add_node(
        target_id,
        kind="target",
        label=username,
        size=24,
        color=COLOR_TARGET,
        title=f"Target Query: {username}",
    )

    # 2. Add found accounts
    for r in found_accounts:
        site = getattr(r, "site_name", "Unknown")
        acc_id = f"acc:{site}"
        url = getattr(r, "url_user", None) or getattr(r, "url_main", "") or ""

        G.add_node(
            acc_id,
            kind="account",
            label=site,
            url=url,
            site=site,
            size=16,
            color=COLOR_ACCOUNT,
            title=f"Account on {site}: {url}",
        )
        G.add_edge(target_id, acc_id, weight=1.0, reason="claimed_account")

        # 3. Add enrichment evidences per account — discovered from the
        # dynamic field model, so every scheme's names/emails/phones/links
        # contribute without a key list.
        data = dict(enrichments.get(url) or {})
        ids_data = getattr(r, "ids_data", None)
        if isinstance(ids_data, dict) and ids_data:
            data["extracted_ids"] = ids_data

        from core.fields import build_sections

        for section in build_sections(data):
            if section.key == "media":
                # Avatar/banner URLs are not identity evidence.
                continue
            for field in section.fields:
                if field.kind == "email":
                    email_clean = field.display.strip().lower()
                    if "@" not in email_clean:
                        continue
                    email_node_id = f"email:{email_clean}"
                    if not G.has_node(email_node_id):
                        G.add_node(
                            email_node_id,
                            kind="evidence_email",
                            label=email_clean,
                            size=12,
                            color=COLOR_EMAIL,
                            title=f"Disclosed Email: {email_clean}",
                        )
                    G.add_edge(
                        acc_id, email_node_id, weight=0.95, reason="disclosed_email"
                    )
                    continue
                if field.kind == "phone":
                    phone_clean = field.display.strip()
                    phone_node_id = f"phone:{phone_clean}"
                    if not G.has_node(phone_node_id):
                        G.add_node(
                            phone_node_id,
                            kind="evidence_phone",
                            label=phone_clean,
                            size=10,
                            color=COLOR_PHONE,
                            title=f"Disclosed Phone: {phone_clean}",
                        )
                    G.add_edge(
                        acc_id, phone_node_id, weight=0.9, reason="disclosed_phone"
                    )
                    continue
                if field.kind == "link":
                    lk_str = field.display.strip()
                    if not lk_str.startswith("http") or " " in lk_str:
                        continue
                    link_node_id = f"link:{lk_str.lower()}"
                    if not G.has_node(link_node_id):
                        G.add_node(
                            link_node_id,
                            kind="evidence_link",
                            label=lk_str,
                            url=lk_str,
                            size=10,
                            color=COLOR_LINK,
                            title=f"Profile Link: {lk_str}",
                        )
                    G.add_edge(
                        acc_id, link_node_id, weight=0.7, reason="profile_link"
                    )
                    continue
                if (
                    section.key == "identity"
                    and field.kind == "text"
                    and "name" in field.key.lower()
                    and len(field.display.strip()) > 2
                ):
                    clean_name = field.display.strip().title()
                    name_node_id = f"name:{clean_name.lower()}"
                    if not G.has_node(name_node_id):
                        G.add_node(
                            name_node_id,
                            kind="evidence_name",
                            label=clean_name,
                            size=12,
                            color=COLOR_NAME,
                            title=f"Disclosed Name: {clean_name}",
                        )
                    G.add_edge(
                        acc_id, name_node_id, weight=0.8, reason="disclosed_name"
                    )

    # 4. Add email recovery intelligence
    for er in email_results:
        if isinstance(er, dict) and er.get("exists"):
            domain = er.get("domain") or er.get("name") or "email_platform"
            email_acc_id = f"email_acc:{domain}"
            if not G.has_node(email_acc_id):
                G.add_node(
                    email_acc_id,
                    kind="email_account",
                    label=domain,
                    size=14,
                    color=COLOR_EMAIL,
                    title=f"Registered Email on {domain}",
                )
                G.add_edge(
                    target_id, email_acc_id, weight=0.9, reason="registered_email"
                )

            rec_email = er.get("emailrecovery")
            if rec_email and "@" in rec_email:
                rec_node_id = f"rec_email:{rec_email.strip().lower()}"
                if not G.has_node(rec_node_id):
                    G.add_node(
                        rec_node_id,
                        kind="evidence_email",
                        label=rec_email,
                        size=10,
                        color=COLOR_EMAIL,
                        title=f"Recovery Email Hint: {rec_email}",
                    )
                G.add_edge(
                    email_acc_id, rec_node_id, weight=0.85, reason="recovery_hint"
                )

            phone = er.get("phoneNumber")
            if phone:
                phone_node_id = f"phone:{phone.strip()}"
                if not G.has_node(phone_node_id):
                    G.add_node(
                        phone_node_id,
                        kind="evidence_phone",
                        label=phone,
                        size=10,
                        color=COLOR_PHONE,
                        title=f"Recovery Phone Hint: {phone}",
                    )
                G.add_edge(
                    email_acc_id, phone_node_id, weight=0.85, reason="recovery_phone"
                )

    logger.info(
        "Identity graph built for %s: %d nodes, %d edges",
        username,
        len(G.nodes),
        len(G.edges),
    )
    return G


def export_cytoscape_json(G: Any) -> dict | None:
    """Export graph in Cytoscape.js format for interactive visualization."""
    if not _NETWORKX_AVAILABLE or G is None:
        return None
    try:
        return cytoscape_data(G)
    except Exception as exc:
        logger.warning("Cytoscape export failed: %s", exc)
        return None


def export_node_link_json(G: Any) -> dict | None:
    """Export graph in standard Node-Link JSON format."""
    if not _NETWORKX_AVAILABLE or G is None:
        return None
    try:
        return node_link_data(G)
    except Exception as exc:
        logger.warning("Node-Link export failed: %s", exc)
        return None


def get_graph_analytics(G: Any) -> dict:
    """Compute centralities, clusters, and graph metrics."""
    if not _NETWORKX_AVAILABLE or G is None or len(G.nodes) == 0:
        return {
            "nodes": 0,
            "edges": 0,
            "components": 0,
            "density": 0.0,
            "communities": [],
            "bridge_nodes": [],
        }

    components = list(nx.connected_components(G))
    degree_cent = nx.degree_centrality(G)
    # Every node, ranked — the dialog scrolls; nothing is hidden.
    top_canonical = sorted(degree_cent.items(), key=lambda x: x[1], reverse=True)

    # P4-7: evidence communities (greedy modularity — pure Python, uses our
    # edge weights) + bridge nodes (betweenness).
    communities = []
    try:
        from networkx.algorithms.community import greedy_modularity_communities

        comms = list(greedy_modularity_communities(G))
        communities = sorted(
            (
                {
                    "size": len(c),
                    "members": [G.nodes[m].get("label", m) for m in c],
                }
                for c in comms
            ),
            key=lambda x: x["size"],
            reverse=True,
        )
    except Exception as exc:
        logger.debug("Community detection skipped: %s", exc)

    bridges = []
    if len(G.nodes) > 0:
        try:
            bc = nx.betweenness_centrality(G)
            bridges = sorted(
                (
                    {"label": G.nodes[n].get("label", n), "score": round(s, 3)}
                    for n, s in bc.items()
                    if s > 0
                ),
                key=lambda x: x["score"],
                reverse=True,
            )
        except Exception as exc:
            logger.debug("Betweenness skipped: %s", exc)

    return {
        "nodes": len(G.nodes),
        "edges": len(G.edges),
        "components": len(components),
        "component_sizes": [len(c) for c in components],
        "density": round(nx.density(G), 3),
        "communities": communities,
        "bridge_nodes": bridges,
        "top_canonical_nodes": [
            {
                "id": node_id,
                "label": G.nodes[node_id].get("label", node_id),
                "centrality": round(score, 3),
            }
            for node_id, score in top_canonical
        ],
    }


def export_cypher(G: Any) -> str:
    """Neo4j-style Cypher statements for the identity graph (P3-5)."""
    if not _NETWORKX_AVAILABLE or G is None:
        return ""

    def esc(value) -> str:
        return str(value).replace("\\", "\\\\").replace("'", "\\'")

    lines = ["// Sherlock identity graph — Cypher export"]
    for n, d in G.nodes(data=True):
        kind = str(d.get("kind", "node"))
        label = esc(d.get("label", n))
        lines.append(f"MERGE (`{kind}`:Entity {{id: '{esc(n)}', label: '{label}'}});")
    for u, v, d in G.edges(data=True):
        reason = esc(d.get("reason", "linked"))
        lines.append(
            f"MATCH (a {{id: '{esc(u)}'}}), (b {{id: '{esc(v)}'}}) "
            f"MERGE (a)-[:LINK {{reason: '{reason}'}}]->(b);"
        )
    logger.info(
        "Cypher export: %d nodes, %d edges", len(G.nodes), len(G.edges)
    )
    return "\n".join(lines) + "\n"


class _PyvisTemplateLoader(BaseLoader):
    """Read pyvis templates through importlib resources, including zip paths.

    pyvis ships a `FileSystemLoader` rooted at its package directory. Android
    packages site-packages as `sitepackages.zip`, so that loader reports
    `'template.html' not found` even though the template exists inside the zip.
    """

    def get_source(self, environment, template):
        try:
            from importlib.resources import files

            text = (
                files("pyvis")
                .joinpath("templates")
                .joinpath(template)
                .read_text(encoding="utf-8")
            )
            return text, template, lambda: True
        except Exception:
            pass

        import sys
        import zipfile

        for entry in sys.path:
            if not str(entry).endswith(".zip"):
                continue
            try:
                with zipfile.ZipFile(entry) as archive:
                    text = archive.read(
                        f"pyvis/templates/{template}"
                    ).decode("utf-8")
                return text, template, lambda: True
            except (KeyError, OSError, zipfile.BadZipFile):
                continue
        raise TemplateNotFound(template)


_graph_lock = threading.Lock()
_graph_server: ThreadingHTTPServer | None = None
_graph_thread: threading.Thread | None = None
_graph_path = None
_graph_token: str | None = None
_graph_url: str | None = None


class _GraphFileHandler(BaseHTTPRequestHandler):
    """Serve exactly one graph HTML file over loopback, nothing else."""

    def __init__(self, *args, html_path=None, token=None, **kwargs):
        self._html_path = html_path
        self._token = token
        super().__init__(*args, **kwargs)

    def _host_ok(self) -> bool:
        port = self.server.server_port
        host = self.headers.get("Host", "")
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _serve(self, *, head: bool) -> None:
        expected = f"/view/{self._token}/identity_graph.html"
        if (
            not self._host_ok()
            or self._html_path is None
            or self.path.split("?", 1)[0] != expected
        ):
            self.send_error(404)
            return
        try:
            payload = self._html_path.read_bytes()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            self.wfile.write(payload)

    def do_GET(self):
        self._serve(head=False)

    def do_HEAD(self):
        self._serve(head=True)

    def log_message(self, _format, *args):
        logger.debug("Graph viewer server: " + _format, *args)


def _stop_graph_server_locked() -> None:
    """Stop and clear the current server. Caller holds `_graph_lock`."""
    global _graph_server, _graph_thread, _graph_path, _graph_token, _graph_url
    server, thread = _graph_server, _graph_thread
    _graph_server = None
    _graph_thread = None
    _graph_path = None
    _graph_token = None
    _graph_url = None
    if server is None:
        return
    try:
        server.shutdown()
        server.server_close()
    except Exception as exc:
        logger.debug("Graph viewer server stop failed: %s", exc)
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=2.0)


def stop_graph_server() -> None:
    with _graph_lock:
        _stop_graph_server_locked()


def serve_graph_html(html_path: Any) -> str | None:
    """Serve the viewer over loopback so Android can open it.

    `file://` URIs are rejected by Android's StrictMode (FileUriExposed) when
    handed to another app, which is why the desktop viewer worked while the
    phone failed. A loopback HTTP URL is an ordinary web URL for the browser.
    """
    global _graph_server, _graph_thread, _graph_path, _graph_token, _graph_url

    from pathlib import Path

    path = Path(html_path).resolve()
    if not path.is_file():
        return None
    with _graph_lock:
        if (
            _graph_server is not None
            and _graph_thread is not None
            and _graph_thread.is_alive()
            and _graph_path == path
            and _graph_url
        ):
            return _graph_url
        _stop_graph_server_locked()

        token = secrets.token_urlsafe(16)
        server = None
        try:
            handler = partial(_GraphFileHandler, html_path=path, token=token)
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(
                target=server.serve_forever, name="graph-viewer", daemon=True
            )
            thread.start()
        except Exception as exc:
            if server is not None:
                try:
                    server.server_close()
                except Exception:
                    pass
            logger.warning("Graph viewer server failed: %s", exc)
            return None
        _graph_server = server
        _graph_thread = thread
        _graph_path = path
        _graph_token = token
        _graph_url = (
            f"http://127.0.0.1:{server.server_port}"
            f"/view/{token}/identity_graph.html"
        )
        return _graph_url


def export_pyvis_html(G: Any, out_path: Any) -> Any:
    """Write a self-contained interactive graph (P4-6, pyvis inline CDN).

    Returns the written Path, or None (logged) on any failure — the caller
    surfaces a visible error per the owner's no-swallowing rule.
    """
    if not _NETWORKX_AVAILABLE or G is None or len(G.nodes) == 0:
        return None
    try:
        from pyvis.network import Network
    except Exception as exc:
        logger.warning("pyvis unavailable for interactive viewer: %s", exc)
        return None
    try:
        net = Network(
            height="640px",
            width="100%",
            bgcolor="#1E1E2E",
            font_color="#EEEEEE",
            notebook=False,
            directed=False,
            cdn_resources="in_line",
        )
        # Android ships pyvis inside sitepackages.zip; its default
        # FileSystemLoader cannot see the template tree there.
        net.templateEnv = Environment(loader=_PyvisTemplateLoader())
        for n, d in G.nodes(data=True):
            net.add_node(
                n,
                label=str(d.get("label", n)),
                title=str(d.get("title", "")),
                color=str(d.get("color", "#D4AF37")),
                size=int(d.get("size", 12)),
            )
        for u, v, d in G.edges(data=True):
            net.add_edge(u, v, title=str(d.get("reason", "linked")))
        from pathlib import Path

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(net.generate_html(notebook=False), encoding="utf-8")
        os.replace(tmp, out)
        logger.info("Interactive graph written: %s", out)
        return out
    except Exception as exc:
        logger.warning("pyvis graph export failed: %s", exc)
        return None
