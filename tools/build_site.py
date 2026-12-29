"""Build the reader from the single Markdown source in docs/ (standard library only)."""
from pathlib import Path
import html
import json
import shutil

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'
SITE = ROOT / '_site'

CHROME = {
    'zh': {
        'HTML_LANG': 'zh-CN',
        'PAGE_TITLE': 'How-Agentic：从零开始设计智能体',
        'PAGE_DESCRIPTION': 'How-Agentic：从零开始设计智能体。上篇：智能体基础；下篇：专题设计与实践。',
        'BRAND_ARIA': 'How-Agentic 首页',
        'SEARCH_PLACEHOLDER': '搜索全书关键词',
        'SEARCH_CLEAR_ARIA': '清空搜索',
        'SEARCH_RESULTS_ARIA': '全书搜索结果',
        'LANG_SWITCH_HREF': '../en/',
        'LANG_SWITCH_TARGET': 'en',
        'LANG_SWITCH_ARIA': 'Switch to English',
        'LANG_SWITCH_LABEL': 'EN',
        'LANG_CURRENT_LABEL': '中文',
        'THEME_ARIA': '切换深浅色',
        'MENU_OPEN_ARIA': '打开目录',
        'MENU_CLOSE_ARIA': '关闭目录',
        'HERO_LEAD': '从会回答，到会行动。',
        'HERO_BODY': '从零开始设计智能体。从基本概念出发，理解上下文、记忆、工具和运行系统如何共同支持行动，再沿独立专题开展系统设计与实验实践。',
        'HERO_ALT': 'How-Agentic 封面图',
        'LOADING_TEXT': '正在载入文档...',
        'PAGINATION_ARIA': '前后篇导航',
        'SIDEBAR_TITLE': '阅读目录',
        'CHAPTER_NAV_ARIA': '章节',
    },
    'en': {
        'HTML_LANG': 'en',
        'PAGE_TITLE': 'How-Agentic: Designing an AI Agent from Scratch',
        'PAGE_DESCRIPTION': 'How-Agentic: Designing an AI Agent from Scratch. Part I: Agent Fundamentals; Part II: System Design and Practice.',
        'BRAND_ARIA': 'How-Agentic Home',
        'SEARCH_PLACEHOLDER': 'Search across the book',
        'SEARCH_CLEAR_ARIA': 'Clear search',
        'SEARCH_RESULTS_ARIA': 'Book search results',
        'LANG_SWITCH_HREF': '../zh/',
        'LANG_SWITCH_TARGET': 'zh',
        'LANG_SWITCH_ARIA': '切换到简体中文',
        'LANG_SWITCH_LABEL': '中文',
        'LANG_CURRENT_LABEL': 'EN',
        'THEME_ARIA': 'Toggle light and dark theme',
        'MENU_OPEN_ARIA': 'Open contents',
        'MENU_CLOSE_ARIA': 'Close contents',
        'HERO_LEAD': 'From answering questions to taking action.',
        'HERO_BODY': 'Designing an AI Agent from Scratch. Start with core concepts to see how context, memory, tools, and runtime systems support action, then explore independent topics through system design and hands-on experiments.',
        'HERO_ALT': 'How-Agentic Cover',
        'LOADING_TEXT': 'Loading document...',
        'PAGINATION_ARIA': 'Chapter pagination',
        'SIDEBAR_TITLE': 'Contents',
        'CHAPTER_NAV_ARIA': 'Chapters',
    },
}


def build_learning_notes():
    """把个人学习首页与笔记产物复制进 _site/notes/，不覆盖官方阅读器首页。"""
    home = ROOT / 'index.html'
    if not home.exists():
        return
    notes = SITE / 'notes'
    notes.mkdir(exist_ok=True)
    shutil.copy2(home, notes / 'index.html')
    note_files = (
        'code/chapter02/第二章学习笔记.html', 'code/chapter02/第二章学习笔记.md',
        'code/chapter03/第三章学习笔记.html', 'code/chapter03/第三章学习笔记.md',
        'code/chapter04/第四章学习笔记.html', 'code/chapter04/第四章学习笔记.md',
        'code/chapter05/第五章学习笔记.html', 'code/chapter05/第五章学习笔记.md',
    )
    for rel in note_files:
        source = ROOT / rel
        if source.exists():
            destination = notes / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    print('Built learning notes into', notes)


def build():
    config = json.loads((ROOT / 'site.json').read_text(encoding='utf-8'))
    from check_site import check
    check()
    SITE.mkdir(exist_ok=True)
    shutil.copytree(DOCS/'assets', SITE/'assets', dirs_exist_ok=True)
    template = (ROOT/'tools/reader.html').read_text(encoding='utf-8')
    published_languages = [lang for lang, s in config['languages'].items() if s['published']]
    for language, settings in config['languages'].items():
        if not settings['published']:
            continue
        shutil.copytree(DOCS/language, SITE/language, dirs_exist_ok=True)
        rows = [p for p in config['pages'] if p['file'].startswith(language+'/')]
        nav, mapping, previous_group = [], {}, None
        for page in rows:
            if page['group'] != previous_group:
                if page['group']:
                    nav.append(f'<h2 class="nav-section">{html.escape(page["group"])}</h2>')
                previous_group = page['group']
            slug, title = page['slug'], html.escape(page['title'])
            nav.append(f'<section class="chapter-group" data-slug="{slug}"><a class="chapter-link" href="#{slug}" data-slug="{slug}"><strong>{title}</strong></a><div class="chapter-outline" data-outline-for="{slug}"></div></section>')
            mapping[slug] = {'title':page['title'], 'file':'./'+page['file'].split('/',1)[1]}
            if page.get('source'):
                source = ROOT/page['source']
                destination = SITE/page['file']
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                mapping[slug]['source'] = page['source']
        generated = 'window.HOW_AGENTIC_LANGUAGE = '+json.dumps(language)+';\nwindow.HOW_AGENTIC_CHAPTERS = '+json.dumps(mapping,ensure_ascii=False,indent=2)+';\n'
        (SITE/language/'chapters.js').write_text(generated,encoding='utf-8')
        page = template.replace('<!-- CHAPTER_NAV -->','\n'.join(nav))
        page = page.replace('../assets/site/chapters.js', './chapters.js')
        chrome = CHROME.get(language, CHROME['zh'])
        for token, value in chrome.items():
            page = page.replace(f'<!-- {token} -->', html.escape(value, quote=True))
        (SITE/language/'index.html').write_text(page,encoding='utf-8')
    (SITE/'.nojekyll').touch()
    default_lang = config.get('default_language', 'zh')
    root_html = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>How-Agentic</title><script>var l=localStorage.getItem('ha-lang');var t=(l==='en'||l==='zh')?l:{json.dumps(default_lang)};location.replace('./'+t+'/'+location.search+location.hash)</script><p><a href="./zh/">进入中文阅读</a> · <a href="./en/">Read in English</a></p></html>'''
    (SITE/'index.html').write_text(root_html, encoding='utf-8')
    build_learning_notes()
    print(f'Built {len(config["pages"])} pages ({", ".join(published_languages)}) into {SITE}')


if __name__ == '__main__':
    build()
