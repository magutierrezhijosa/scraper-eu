"""
Scraper para el proyecto HouseInc (IEECP).
Extrae todos los PDFs con sus títulos y los guarda en un CSV.
"""

import csv
import os
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

URL = "https://ieecp.org/projects/houseinc/"
OUTPUT = "houseinc_pdfs.csv"


def fetch_html(url: str) -> str:
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    return resp.text


def parse_pdfs(html: str, base_url: str) -> list[dict]:
    """
    Encuentra todos los links a PDF en la página,
    e intenta inferir el mejor título posible según el contexto.
    """
    soup = BeautifulSoup(html, "lxml")
    pdf_entries: list[dict] = []
    seen_urls: set[str] = set()

    # --- Estrategia: buscar <a> con href terminado en .pdf ---
    for a_tag in soup.find_all("a", href=re.compile(r"\.pdf$", re.I)):
        href = a_tag.get("href", "").strip()
        if not href:
            continue

        full_url = urljoin(base_url, href)
        # Normalizar: eliminar fragmentos, query params, etc.
        clean_url = full_url.split("#")[0]

        # Evitar duplicados
        if clean_url in seen_urls:
            continue
        seen_urls.add(clean_url)

        title = infer_title(a_tag)
        pdf_entries.append({"title": title, "url": clean_url})

    return pdf_entries


def infer_title(a_tag: Tag) -> str:
    """
    Intenta obtener el mejor título para un link a PDF:
    1. Texto directo del <a>
    2. Texto del <a> ignorando hijos <img>
    3. Contexto del heading anterior
    4. Atributo title del <a>
    Fallback: "Sin título"
    """
    # Texto directo del tag
    direct = a_tag.get_text(strip=True).strip(" ,;.")
    if direct and len(direct) > 3:
        # Si empieza con numero suelto tipo "6.1", prefijar con "D"
        if re.match(r"^\d+\.\d+\s*–", direct):
            direct = "D" + direct
        return direct

    # Atributo title
    title_attr = a_tag.get("title", "")
    if title_attr:
        return title_attr

    # Intentar con el heading anterior (h1-h6) o el contenedor padre
    parent_section = a_tag.find_parent(["section", "div", "article", "li"])
    if parent_section:
        heading = parent_section.find_previous(["h1", "h2", "h3", "h4", "h5", "h6"])
        if heading:
            h_text = heading.get_text(strip=True)
            if h_text:
                return f"{h_text} - {a_tag.get_text(strip=True)}"

    return direct or "Sin título"


def extract_section_titles(soup: BeautifulSoup, base_url: str) -> list[dict]:
    """
    Estrategia complementaria: busca bloques tipo "Resources/materials",
    Reports, etc. y extrae los PDFs que cuelgan de cada sección.
    """
    entries: list[dict] = []
    seen: set[str] = set()

    # Buscar headings h2/h3 que suelen ser títulos de secciones
    for heading in soup.find_all(["h2", "h3", "h4"]):
        section_title = heading.get_text(strip=True)
        if not section_title:
            continue

        # Hermano siguiente o contenedor
        container = heading.find_next(["ul", "div", "p", "table"])
        if not container:
            continue

        for a_tag in container.find_all("a", href=re.compile(r"\.pdf$", re.I)):
            href = a_tag.get("href", "").strip()
            if not href:
                continue
            full_url = urljoin(base_url, href).split("#")[0]

            # Texto del enlace
            link_text = a_tag.get_text(strip=True)
            if not link_text:
                # Intentar con el strong dentro
                strong = a_tag.find("strong")
                link_text = strong.get_text(strip=True) if strong else ""

            # Si el link tiene una coma o guión, limpiar
            title = link_text if link_text else "Sin título"
            # Prefijar con sección si el título es muy corto o genérico
            if len(title) < 10 or title.lower() in ("pdf", "download", "ver"):
                title = f"{section_title} - {title}"

            if full_url not in seen:
                seen.add(full_url)
                entries.append({"title": title, "url": full_url})

    return entries


def deduplicate(entries: list[dict]) -> list[dict]:
    """Elimina entradas duplicadas por URL, conservando el primer título."""
    seen: set[str] = set()
    result: list[dict] = []
    for entry in entries:
        if entry["url"] not in seen:
            seen.add(entry["url"])
            result.append(entry)
    return result


def save_csv(entries: list[dict], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["title", "url"])
        writer.writeheader()
        writer.writerows(entries)
    print(f"✓ CSV guardado: {path} ({len(entries)} registros)")


def verify_csv(path: str, entries: list[dict]) -> list[str]:
    """Verifica el CSV: integridad, duplicados, URLs rotas."""
    issues: list[str] = []

    # Leer el CSV
    with open(path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    if len(rows) != len(entries):
        issues.append(f"Diferencia de filas: CSV={len(rows)}, memoria={len(entries)}")

    # Verificar encabezados
    expected_headers = {"title", "url"}
    actual_headers = set(rows[0].keys()) if rows else set()
    if actual_headers != expected_headers:
        issues.append(f"Encabezados incorrectos: {actual_headers}")

    # Buscar duplicados por URL
    urls = [r["url"] for r in rows]
    dups = {u for u in urls if urls.count(u) > 1}
    if dups:
        issues.append(f"URLs duplicadas encontradas: {len(dups)}")

    # Buscar títulos vacíos
    empty_titles = [r for r in rows if not r.get("title", "").strip()]
    if empty_titles:
        issues.append(f"Títulos vacíos: {len(empty_titles)}")

    # Verificar que las URLs sean válidos PDFs (HEAD request)
    print("\n-> Verificando URLs con HEAD request...")
    valid_count = 0
    invalid_count = 0
    for i, row in enumerate(rows, 1):
        try:
            resp = requests.head(row["url"], timeout=10, allow_redirects=True)
            ct = resp.headers.get("Content-Type", "")
            if resp.status_code == 200 and "pdf" in ct:
                valid_count += 1
            elif resp.status_code == 200 and "pdf" not in ct:
                # Algunos servidores no devuelven content-type correcto
                # Intentamos con un GET partial
                resp2 = requests.get(
                    row["url"], timeout=10, stream=True, allow_redirects=True
                )
                chunk = resp2.raw.read(5)
                if chunk[:4] == b"%PDF":
                    valid_count += 1
                else:
                    invalid_count += 1
                    issues.append(
                        f"No es PDF (content-type: {ct}) → {row['url']}"
                    )
            else:
                invalid_count += 1
                issues.append(
                    f"HTTP {resp.status_code} → {row['url']}"
                )
        except requests.RequestException as e:
            invalid_count += 1
            issues.append(f"Error al acceder {row['url']}: {e}")

        # Feedback cada 10
        if i % 10 == 0:
            print(f"  ... verificados {i}/{len(rows)}")

    # Resumen
    if issues:
        print(f"\n!! Problemas encontrados ({len(issues)}):")
        for issue in issues:
            print(f"  - {issue}")
    else:
        print("\nVerificacion completa: sin problemas.")

    return issues


def main() -> None:
    print("=" * 60)
    print("  Scraper HouseInc — PDFs")
    print("=" * 60)

    # 1. Fetch HTML
    ARROW = "->"
    CHECK = "OK"
    CROSS = "XX"

    print(f"\n{ARROW} Fetching {URL} ...")
    html = fetch_html(URL)
    print(f"  HTML obtenido: {len(html)} bytes")

    # 2. Parse PDFs (dos estrategias)
    soup = BeautifulSoup(html, "lxml")
    base_url = URL

    entries_a = parse_pdfs(html, base_url)
    print(f"  Estrategia 1 (enlaces directos): {len(entries_a)} PDFs")

    entries_b = extract_section_titles(soup, base_url)
    print(f"  Estrategia 2 (secciones): {len(entries_b)} PDFs")

    # Combinar y deduplicar
    all_entries = deduplicate(entries_a + entries_b)
    print(f"\n  Total despues de deduplicar: {len(all_entries)} PDFs unicos")

    # Ordenar por URL
    all_entries.sort(key=lambda e: e["url"])

    # 3. Guardar CSV
    save_csv(all_entries, OUTPUT)

    # 4. Verificar
    issues = verify_csv(OUTPUT, all_entries)

    print("\n" + "=" * 60)
    print("  Resumen final:")
    print(f"    PDFs encontrados: {len(all_entries)}")
    print(f"    Archivo: {OUTPUT}")
    status = "Sin errores" if not issues else f"{len(issues)} problema(s)"
    print(f"    Estado: {status}")
    print("=" * 60)


if __name__ == "__main__":
    main()
