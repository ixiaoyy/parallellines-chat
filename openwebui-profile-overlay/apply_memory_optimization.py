"""仅在构建完整版 Open WebUI v0.12.5 后端时预处理更新日志、延迟文档依赖。"""
import hashlib
import json
from pathlib import Path
import sys
from textwrap import indent

import markdown
from bs4 import BeautifulSoup


# 这三个文件不经过前序补丁；复用上游解析代码前先核对完整源码。
BASELINES = {
    'env.py': '6edcd0637d956544b922935521fff3832741434c062bc986acca9efb4c75b04c',
    'routers/retrieval.py': '96664b3d7ea2acbcc4e246648641b1f4d47624aae9d9db75330c7003eca45755',
    'retrieval/utils.py': 'bf1ee4f8dd865abdc31619517c7e7cb414c31265bc39d2c2bbe09713da937397',
}


def prepare_changelog(source, root):
    """用已核准的 env.py 解析镜像自带的完整日志，返回启动源码和接口所需的五条记录。"""
    start = source.index('# Function to parse each section')
    end = source.index('\n', source.index('CHANGELOG = changelog_json', start))
    # 只执行固定基线中的纯解析段，不导入 env.py，不触发配置、目录或数据初始化。
    parser = source[start:source.index('try:\n    changelog_path', start)]
    parser += source[source.index('html_content = markdown.markdown', start):end]
    scope = {
        'markdown': markdown,
        'BeautifulSoup': BeautifulSoup,
        'changelog_content': (root.parent.parent / 'CHANGELOG.md').read_text(encoding='utf-8'),
    }
    exec(compile(parser, 'env.py:changelog', 'exec'), scope)

    # 保留原文件及 /api/changelog 的顺序、字段和 HTML，不在每个进程中常驻整棵解析树。
    contract = 'return {key: CHANGELOG[key] for idx, key in enumerate(CHANGELOG) if idx < 5}'
    if contract not in (root / 'main.py').read_text(encoding='utf-8'):
        raise ValueError('review the upstream /api/changelog response before changing the snapshot')
    recent = dict(list(scope['CHANGELOG'].items())[:5])
    if len(recent) != 5:
        raise ValueError('incomplete Open WebUI changelog')
    replacement = """# 在镜像构建时按上游规则生成，原始 CHANGELOG.md 保留在应用目录。
CHANGELOG = json.loads((OPEN_WEBUI_DIR / 'changelog.latest.json').read_text(encoding='utf-8'))"""
    source = source[:start] + replacement + source[end:]
    for line in ('import pkgutil\n', 'import markdown\n', 'from bs4 import BeautifulSoup\n'):
        source = source.replace(line, '', 1)
    return source, json.dumps(recent, ensure_ascii=False, separators=(',', ':'))


def defer_splitters(source):
    """将原分块器导入移入已有工作线程的 split 分支，保留全部分块策略。"""
    start = source.index('from langchain_text_splitters import (')
    imports = source[start:source.index(')\n', start) + 2]
    marker = '    if split:\n'
    return source.replace(imports, '', 1).replace(
        marker,
        marker + '        # 仅实际分块时加载分词、文本和模型相关依赖。\n' + indent(imports, '        ') + '\n',
        1,
    )


def defer_retrievers(source):
    """原生检索未命中且有文档时才加载组合检索器，避免首次导入阻塞异步事件循环。"""
    start = source.index('from langchain_classic.retrievers import (')
    imports = source[start:source.index(')\n', start) + 2]
    loader = '''def _load_hybrid_retrievers():
    """返回混合检索需要的压缩和融合检索器类，不创建或共享请求实例。"""
''' + indent(imports, '    ') + '''    return ContextualCompressionRetriever, EnsembleRetriever


'''
    function = 'async def query_doc_with_hybrid_search('
    marker = '    from rank_bm25 import BM25Okapi\n'
    source = source.replace(imports, '', 1).replace(function, loader + function, 1)
    return source.replace(marker, marker + '''
    # 普通聊天、原生检索成功及空结果都不需要这组依赖。
    ContextualCompressionRetriever, EnsembleRetriever = await asyncio.to_thread(_load_hybrid_retrievers)
''', 1)


def apply(root):
    """核对隔离镜像的 open_webui 目录，全部源码可编译后才写入补丁和日志快照。"""
    sources = {}
    for name, expected in BASELINES.items():
        raw = (root / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f'unexpected Open WebUI v0.12.5 source: {name}')
        sources[name] = raw.decode('utf-8')

    sources['env.py'], snapshot = prepare_changelog(sources['env.py'], root)
    sources['routers/retrieval.py'] = defer_splitters(sources['routers/retrieval.py'])
    sources['retrieval/utils.py'] = defer_retrievers(sources['retrieval/utils.py'])
    for name, source in sources.items():
        compile(source, name, 'exec')
    (root / 'changelog.latest.json').write_bytes(snapshot.encode('utf-8'))
    for name, source in sources.items():
        (root / name).write_bytes(source.encode('utf-8'))


if __name__ == '__main__':
    apply(Path(sys.argv[1]))
