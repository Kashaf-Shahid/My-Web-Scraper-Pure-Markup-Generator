#!/usr/bin/env python3
"""
clean_html.py (extended)
Cleans an HTML file by removing:
 - PHP blocks (<?php ... ?> and <?= ... ?>)
 - <script> ... </script> tags (including JSON LD scripts)
 - Elementor/WordPress shortcodes
 - inline event attributes (onclick, onmouseover, etc.) and javascript: hrefs
 - Optional: plugin assets/wrappers (--remove-plugins)
 - Optional: remove HTML comments (--remove-comments)
 - Optional: aggressive removal of bracketed shortcodes (--aggressive)
 - Optional: minify output (--minify) to reduce total lines

Usage:
    python scraping.py input.html -o cleaned.html --remove-plugins --minify

Flags:
    --remove-plugins           remove plugin-related <script>/<link> and plugin wrapper elements (best-effort)
    --remove-comments          remove HTML comments
    --minify                   collapse whitespace / remove blank lines (reduces final line count)
    --aggressive               remove any [ ... ] bracket content (dangerous)
    --no-placeholders          don't write <!-- REMOVED_PHP_BLOCK --> where PHP was removed
    --remove-vars              attempt to remove JS var = { ... } outside scripts (risky)
    --remove-json-outside-scripts  attempt to remove JSON-like blocks outside <script> (risky)
    --parser {lxml,html.parser,html5lib} choose parser (default lxml)
"""

import argparse
import re
import os
from bs4 import BeautifulSoup, Comment

# ------------------------
# Helpers / removal utils
# ------------------------

def remove_php(content, insert_placeholder=True):
    # Avoid removing <?xml ... ?> by negative lookahead
    php_pattern = re.compile(r'<\?(?!xml)(?:php|=)?[\s\S]*?\?>', re.IGNORECASE)
    if insert_placeholder:
        cleaned, count = php_pattern.subn('<!-- REMOVED_PHP_BLOCK -->', content)
    else:
        cleaned, count = php_pattern.subn('', content)
    return cleaned, count

def remove_elementor_shortcodes(content, aggressive=False):
    if aggressive:
        pattern = re.compile(r'\[[^\]]{0,2000}\]', re.DOTALL)
    else:
        pattern = re.compile(
            r'\[(?:elementor|elementor-template|elementor_library|vc_row|vc_column|vc_column_text|vc_row_inner|gallery|caption|siteorigin_widget|wp:)[^\]]*\]',
            re.IGNORECASE
        )
    cleaned, count = pattern.subn('', content)
    return cleaned, count

def remove_script_tags(soup):
    scripts = soup.find_all('script')
    count = 0
    for s in scripts:
        s.decompose()
        count += 1
    return count

def remove_event_attributes(soup):
    count = 0
    for tag in soup.find_all(True):
        for attr in list(tag.attrs.keys()):
            low = attr.lower()
            if low.startswith('on'):  # onclick, onload...
                del tag.attrs[attr]
                count += 1
            elif low == 'href':
                val = tag.get('href')
                if isinstance(val, str) and val.strip().lower().startswith('javascript:'):
                    del tag.attrs['href']
                    count += 1
    return count

def remove_js_var_assignments(text):
    pattern = re.compile(r'var\s+\w+\s*=\s*\{[\s\S]*?\};', re.MULTILINE)
    cleaned, count = pattern.subn('', text)
    return cleaned, count

# ------------------------
# New plugin removers
# ------------------------

def inside_header_or_footer(tag):
    # Walk up parents to see if inside header/footer
    for parent in tag.parents:
        if getattr(parent, 'name', None) in ('header', 'footer'):
            return True
    return False

def remove_plugin_assets_and_wrappers(soup, verbose=True):
    """
    Heuristics:
    - Remove <script> or <link> tags whose src/href contains common plugin paths like 'wp-content/plugins' or '/plugins/' or plugin names.
    - Remove elements whose class/id contains keywords like 'plugin', 'wp-', 'elementor', 'vc-', 'widget', but skip those inside header/footer.
    - Return counts of removed assets and wrappers.
    """
    removed_assets = 0
    removed_wrappers = 0

    plugin_path_patterns = [
        re.compile(r'wp-content[/\\]plugins', re.IGNORECASE),
        re.compile(r'/plugins/', re.IGNORECASE),
        re.compile(r'plugins[/-]', re.IGNORECASE),
        re.compile(r'elementor', re.IGNORECASE),
        re.compile(r'vc_?|vc-?row', re.IGNORECASE),
        re.compile(r'woocommerce', re.IGNORECASE),
    ]

    # Remove <script> and <link> assets that look plugin-related
    for tag in soup.find_all(['script', 'link']):
        if inside_header_or_footer(tag):
            continue  # don't remove assets that live in header/footer
        attr = tag.get('src') or tag.get('href') or ''
        if not attr:
            continue
        for pat in plugin_path_patterns:
            if pat.search(attr):
                tag.decompose()
                removed_assets += 1
                break

    # Remove likely plugin wrapper DIVs/spans (best-effort). Skip header/footer.
    # We'll target elements with class/id containing plugin-like tokens.
    wrapper_tokens = ['plugin', 'wp-', 'elementor', 'vc_row', 'vc_column', 'widget', 'woocommerce', 'edd-']
    # We will search for elements whose class or id contains any of these tokens:
    for token in wrapper_tokens:
        pattern = re.compile(re.escape(token), re.IGNORECASE)
        # find elements with class or id matching pattern
        for el in list(soup.find_all(True, attrs={'class': True})):
            if inside_header_or_footer(el):
                continue
            class_attr = ' '.join(el.get('class') or [])
            if pattern.search(class_attr):
                # If the element contains meaningful textual content (like h1/h2) don't blindly remove it.
                # Remove only if it has no major headings or many child tags with text length small (heuristic).
                text_len = len(el.get_text(strip=True) or '')
                heading = el.find(['h1', 'h2', 'h3', 'h4', 'h5'])
                if heading:
                    continue
                # remove small wrappers or known plugin wrappers
                el.decompose()
                removed_wrappers += 1
        # also check ids
        for el in list(soup.find_all(True, id=True)):
            if inside_header_or_footer(el):
                continue
            id_attr = el.get('id') or ''
            if pattern.search(id_attr):
                text_len = len(el.get_text(strip=True) or '')
                heading = el.find(['h1', 'h2', 'h3'])
                if heading:
                    continue
                el.decompose()
                removed_wrappers += 1

    if verbose:
        print(f'Plugin-related assets removed: {removed_assets}')
        print(f'Plugin-like wrapper elements removed (best-effort): {removed_wrappers}')
    return removed_assets, removed_wrappers

def remove_html_comments(soup):
    comments = soup.find_all(string=lambda text: isinstance(text, Comment))
    count = 0
    for c in comments:
        # preserve special comments if needed? currently remove all
        c.extract()
        count += 1
    return count

# ------------------------
# Minify helper
# ------------------------

def minify_html(text):
    # Remove leading/trailing whitespace
    t = text.strip()
    # Collapse sequences of whitespace between tags
    t = re.sub(r'>\s+<', '><', t)
    # Remove multiple blank lines
    t = re.sub(r'\n\s*\n+', '\n', t)
    # Trim long runs of spaces
    t = re.sub(r'[ \t]{2,}', ' ', t)
    return t

# ------------------------
# Main flow
# ------------------------

def main(args):
    if not os.path.isfile(args.input):
        print(f"Error: input file not found: {args.input}")
        return

    with open(args.input, 'r', encoding='utf-8', errors='replace') as f:
        content = f.read()

    # Backup
    backup_path = args.input + '.bak'
    with open(backup_path, 'w', encoding='utf-8') as b:
        b.write(content)
    print(f'Backup created: {backup_path}')

    # 1) Remove PHP blocks
    content, php_count = remove_php(content, insert_placeholder=not args.no_placeholders)
    print(f'PHP blocks removed/replaced: {php_count}')

    # 2) Remove shortcodes
    content, sc_count = remove_elementor_shortcodes(content, aggressive=args.aggressive)
    print(f'Shortcodes removed: {sc_count}')

    # 3) Parse and remove scripts (initial pass)
    soup = BeautifulSoup(content, args.parser)
    scripts_removed = remove_script_tags(soup)
    print(f'<script> tags removed: {scripts_removed}')

    # 4) Remove inline JS handlers and javascript: hrefs
    event_count = remove_event_attributes(soup)
    print(f'Inline JS attributes removed: {event_count}')

    # 5) Optionally remove plugin assets and wrappers
    if args.remove_plugins:
        removed_assets, removed_wrappers = remove_plugin_assets_and_wrappers(soup, verbose=True)
    else:
        removed_assets = removed_wrappers = 0

    # 6) Optionally remove HTML comments
    comment_count = 0
    if args.remove_comments:
        comment_count = remove_html_comments(soup)
        print(f'HTML comments removed: {comment_count}')

    # 7) Convert to string and optionally remove JS var assignments
    final_html = str(soup)
    if args.remove_vars:
        final_html, var_count = remove_js_var_assignments(final_html)
        print(f'JS var assignment blocks removed (approx): {var_count}')

    # 8) Optional JSON-like removal (risky)
    if args.remove_json_outside_scripts:
        json_pattern = re.compile(r'\{\s*"(?:[^"]|\\")*"\s*:\s*[\s\S]*?\}', re.MULTILINE)
        final_html, json_count = json_pattern.subn('', final_html)
        print(f'JSON-like blocks removed outside scripts (approx): {json_count}')

    # 9) Minify if requested (this will reduce lines)
    if args.minify:
        final_html = minify_html(final_html)
        # Extra step: remove leading/trailing blank lines again
        final_html = re.sub(r'^\s+\n', '', final_html)
        print('Minify applied.')

    out_path = args.output or (os.path.splitext(args.input)[0] + '.cleaned.html')
    with open(out_path, 'w', encoding='utf-8') as o:
        o.write(final_html)

    # Print summary
    print(f'Cleaned HTML saved to: {out_path}')
    print('Summary:')
    print(f'  PHP blocks: {php_count}')
    print(f'  Shortcodes removed: {sc_count}')
    print(f'  <script> tags removed: {scripts_removed}')
    print(f'  Inline JS attrs removed: {event_count}')
    if args.remove_plugins:
        print(f'  Plugin assets removed: {removed_assets}')
        print(f'  Plugin wrappers removed: {removed_wrappers}')
    if args.remove_comments:
        print(f'  Comments removed: {comment_count}')
    if args.minify:
        # give a quick line count hint
        try:
            lines = sum(1 for _ in open(out_path, 'r', encoding='utf-8'))
            print(f'  Final file line count (approx): {lines}')
        except Exception:
            pass
    print('Done. Inspect the cleaned file and use the .bak if you need to restore anything.')

# ------------------------
# CLI
# ------------------------
if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Clean HTML file (remove PHP, JS, JSON, shortcodes, optional plugin cleanup).')
    parser.add_argument('input', help='Path to the input HTML file')
    parser.add_argument('-o', '--output', help='Path to output cleaned HTML file')
    parser.add_argument('--aggressive', action='store_true', help='Aggressively remove all [shortcodes] (may remove bracketed text)')
    parser.add_argument('--no-placeholders', action='store_true', help='Do not insert placeholders where PHP blocks were removed')
    parser.add_argument('--remove-vars', action='store_true', help='Try to remove JS var = { ... } assignments outside <script> tags (risky)')
    parser.add_argument('--remove-json-outside-scripts', action='store_true', help='Attempt to remove JSON-like blocks outside <script> tags (risky)')
    parser.add_argument('--remove-plugins', action='store_true', help='Attempt to remove plugin-related assets and wrapper elements (best-effort)')
    parser.add_argument('--remove-comments', action='store_true', help='Remove HTML comments')
    parser.add_argument('--minify', action='store_true', help='Minify output HTML to reduce lines (collapses whitespace)')
    parser.add_argument('--parser', choices=['lxml','html.parser','html5lib'], default='lxml', help='BeautifulSoup parser to use (default: lxml)')
    args = parser.parse_args()
    main(args)
