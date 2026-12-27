// Code colours for the document viewer (docs/designs/doc-viewer.md): a table of languages and one
// scanner. highlight(text, lang) gives one array of { s, k } per line; k is '', com, str, num, key,
// typ, fn or tag. The pieces of a line joined, and the lines joined with "\n", are the text exactly.
// A line ends at "\n" only: the "\r" of a Windows file is kept, uncoloured, at the line's end,
// so the lines are always text.split('\n') and no coloured piece holds a "\r" of a line end.
// Time is linear: nothing is scanned twice (`find` remembers what it looked for), and every pattern
// that can fail after a run of characters has a bound.

const words = (s) => new Set(s.split(' '));
const DQ = { o: '"', c: '"', esc: '\\' }, SQ = { o: "'", c: "'", esc: '\\' };
const LONG = (q, esc = '\\') => ({ o: q.repeat(3), c: q.repeat(3), esc, ml: true });
const all = (r) => ({ ...r, ml: true });
const raw = (r) => ({ ...r, esc: '', ml: true });
const hole = (r, o, c = '}') => ({ ...r, hole: [o, c] });
const C_COM = { line: ['//'], block: ['/*', '*/'] };
const AT = ['@', /@[A-Za-z_][\w.]*/y, 'fn'];
const VAR = ['$', /\$(?:\{[^}\n]{0,200}\}|\w+|[@*#?!$-])/y, 'typ'];
const PREPROC = [/(#[ \t]{0,20}include)([ \t]{0,20})(<[^>\n]{0,300}>)/y, ['key', '', 'str']];
const HASH_WORD = [/#[ \t]{0,20}[a-z]+/y, 'key'];
const SECTION = [/\[[^\]\n]{0,300}\]{1,2}/y, 'tag'];

const C_KEYS = 'auto break case const continue default do else enum extern for goto if inline register restrict return sizeof static struct switch typedef union volatile while _Atomic _Bool _Generic _Noreturn _Static_assert';
const C_TYPES = 'bool char double float int long short signed unsigned void size_t ssize_t ptrdiff_t wchar_t FILE int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t intptr_t uintptr_t';
const JS_KEYS = 'as async await break case catch class const continue debugger default delete do else export extends finally for from function get if import in instanceof let new of return set static super switch this throw try typeof var void while with yield';
const JAVA_KEYS = 'abstract assert break case catch class const continue default do else enum extends final finally for goto if implements import instanceof interface native new package permits private protected public record return sealed static strictfp super switch synchronized this throw throws transient try var volatile while yield';
const SQL_KEYS = 'add all alter analyze and any as asc begin between by case cast check collate column commit constraint create cross database default delete desc distinct drop else end escape except exists explain fetch for foreign from full function grant group having if in index inner insert intersect into is join key lateral left like limit natural not of offset on or order outer over partition primary procedure recursive references returning returns revoke right rollback row rows select set table temporary then to transaction trigger union unique update using values view when where while window with';
const SQL_TYPES = 'bigint binary bit blob boolean char character date datetime decimal double float int integer interval json jsonb money nchar numeric nvarchar real serial smallint text time timestamp timestamptz tinyint uuid varchar varbinary xml';
const TRUTH = 'true false null';

const js = { ...C_COM, strs: [DQ, SQ, hole(all({ o: '`', c: '`', esc: '\\' }), '${')], keys: JS_KEYS, lits: `${TRUTH} undefined NaN Infinity`, caps: true, regex: true, jsx: true, rules: [AT] };
const ts = { ...js, keys: `${JS_KEYS} abstract declare enum implements infer interface is keyof module namespace override private protected public readonly satisfies type unique`, types: 'any bigint boolean never number object string symbol unknown void' };
const c = { ...C_COM, strs: [DQ, SQ], keys: C_KEYS, types: C_TYPES, lits: `${TRUTH} NULL nullptr`, lead: [PREPROC, HASH_WORD] };
const shell = { line: ['#'], spaced: true, strs: [hole(all(DQ), '$(', ')'), raw(SQ)],
  keys: 'if then else elif fi for in do done while until case esac function select time return exit break continue local export readonly declare typeset unset shift source alias set trap',
  types: 'echo printf read cd pwd test eval exec', word: /[A-Za-z_][\w-]*/y,
  rules: [['\\', /\\[^\n]/y, ''], ['$', /\$\(\(/y, ''], VAR, ['<', /<<</y, ''], ['<', /<<-?[ \t]{0,9}(["'\\]?)([A-Za-z_]\w{0,60})\1?/y, { here: 2 }]] };
const css = { block: ['/*', '*/'], strs: [DQ, SQ], css: true, word: /-{0,2}[A-Za-z_\u00aa-\uffff][\w\u00aa-\uffff-]*/y, lits: 'inherit initial unset none auto transparent currentColor',
  rules: [['u', /url\([^"')\n]{1,500}\)/y, 'str'], ['@', /@[\w-]+/y, 'key'], ['#', /#[\da-fA-F]{3,8}(?![\w-])/y, 'num'], ['.#', /[.#]-?[A-Za-z_][\w-]*/y, 'typ'],
    ['!', /![a-z]+/y, 'key'], ['$', /\$[\w-]+/y, 'typ'], ['-', /--[\w-]+/y, 'typ']] };

const TABLE = {
  c,
  cpp: { ...c, keys: `${C_KEYS} alignas alignof and asm catch class co_await co_return co_yield concept const_cast consteval constexpr constinit decltype delete dynamic_cast explicit export final friend import module mutable namespace new noexcept not operator or override private protected public reinterpret_cast requires static_assert static_cast template this thread_local throw try typeid typename using virtual`,
    types: `${C_TYPES} char8_t char16_t char32_t string string_view vector map set unordered_map unique_ptr shared_ptr optional`,
    rules: [['RuUL', /(?:u8|[uUL])?R"([^\s()\\"]{0,16})\(/y, { k: 'str', end: (m) => `)${m[1]}"` }]] },
  csharp: { ...C_COM, strs: [DQ, SQ], caps: true, lead: [HASH_WORD], lits: TRUTH,
    keys: 'abstract as async await base break case catch checked class const continue default delegate do else enum event explicit extern finally fixed for foreach get global goto if implicit in init interface internal is lock namespace new operator out override params partial private protected public readonly record ref required return sealed set sizeof stackalloc static struct switch this throw try typeof unchecked unsafe using var virtual volatile when where while with yield',
    types: 'bool byte char decimal double dynamic float int long nint nuint object sbyte short string uint ulong ushort void',
    rules: [['$"', /\$*("{3,})/y, { k: 'str', end: (m) => m[1] }], ['$@', /(?:\$@|@\$?)"/y, { open: { c: '"', twice: true, ml: true } }], ['$', /\$(?=")/y, 'str']] },
  java: { ...C_COM, strs: [LONG('"'), DQ, SQ], caps: true, keys: JAVA_KEYS, types: 'boolean byte char double float int long short void', lits: TRUTH, rules: [AT] },
  kotlin: { ...C_COM, nest: true, strs: [hole(LONG('"', ''), '${'), hole(DQ, '${'), SQ], caps: true, lits: TRUTH, rules: [AT],
    keys: 'abstract actual annotation as break by catch class companion const constructor continue crossinline data do else enum expect external final finally for fun get if import in infix init inline inner interface internal is lateinit noinline object open operator out override package private protected public reified return sealed set super suspend tailrec this throw try typealias val value var vararg when where while' },
  swift: { ...C_COM, nest: true, strs: [hole(LONG('"'), '\\(', ')'), hole(DQ, '\\(', ')')], caps: true, lits: 'true false nil',
    keys: 'actor any as associatedtype async await break case catch class continue convenience default defer deinit do else enum extension fallthrough fileprivate final for func get guard if import in indirect init inout internal is isolated lazy let macro mutating nonisolated open operator override private protocol public repeat required rethrows return self Self set some static struct subscript super switch throw throws try typealias unowned var weak where while',
    rules: [AT, ['#', /(#{1,20})"/y, { k: 'str', end: (m) => `"${m[1]}` }], ['#', /#\w+/y, 'key']] },
  go: { ...C_COM, strs: [DQ, SQ, raw({ o: '`', c: '`' })], lits: 'true false nil iota',
    keys: 'break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var',
    types: 'any bool byte comparable complex64 complex128 error float32 float64 int int8 int16 int32 int64 rune string uint uint8 uint16 uint32 uint64 uintptr' },
  rust: { ...C_COM, nest: true, strs: [all(DQ)], caps: true, lits: 'true false',
    keys: 'as async await box break const continue crate dyn else enum extern fn for if impl in let loop macro match mod move mut pub ref return self Self static struct super trait type union unsafe use where while yield',
    types: 'bool char f32 f64 i8 i16 i32 i64 i128 isize str u8 u16 u32 u64 u128 usize',
    rules: [['rbc', /[bc]?r(#{0,99})"/y, { k: 'str', end: (m) => `"${m[1]}` }], ['bc', /[bc](?=["'])/y, 'str'], ["'", /'(?:\\[^\n']{0,12}(?:\\'|')|\\''|[^\\'\n]{1,2}')/y, 'str'], ["'", /'\w+/y, 'typ'],
      ['#', /#!?\[[^\]\n]{0,300}\]/y, 'typ'], ['abcdefghijklmnopqrstuvwxyz_', /[a-z_][a-z0-9_]{0,99}!(?!=)/y, 'fn']] },
  js, ts: { ...ts, jsx: false }, tsx: ts,
  python: { line: ['#'], strs: [LONG('"'), LONG("'"), DQ, SQ], caps: true, lits: 'True False None', rules: [['rRbBuUfFtT', /[rRbBuUfFtT]{1,2}(?=["'])/y, 'str'], AT],
    keys: 'and as assert async await break case class continue def del elif else except finally for from global if import in is lambda match nonlocal not or pass raise return try type while with yield',
    types: 'bool bytes bytearray complex dict float frozenset int list object set str tuple self cls' },
  ruby: { line: ['#'], strs: [hole(all(DQ), '#{'), all(SQ), hole(all({ o: '`', c: '`', esc: '\\' }), '#{')], caps: true, regex: true, lits: 'true false nil',
    keys: 'alias and begin break case class def defined? do else elsif end ensure extend for if in include loop module next not or private protected public raise redo require require_relative rescue retry return self super then undef unless until when while yield attr_accessor attr_reader attr_writer',
    lead: [[/=begin(?!\S)/y, { k: 'com', end: () => '\n=end' }]],
    rules: [['<', /<<[~-]?(["']?)([A-Z_]\w{0,60})\1/y, { here: 2 }], ['$@', /[$@]{1,2}\w+/y, 'typ'], [':', /::/y, ''], [':', /:[A-Za-z_]\w*[?!]?/y, 'str']] },
  php: { line: ['//', '#'], block: ['/*', '*/'], strs: [all(DQ), all(SQ)], caps: true, loose: true, lits: TRUTH,
    keys: 'abstract and array as break callable case catch class clone const continue declare default do echo else elseif empty enddeclare endfor endforeach endif endswitch endwhile enum exit extends final finally fn for foreach function global goto if implements include include_once instanceof insteadof interface isset list match namespace new or print private protected public readonly require require_once return static switch throw trait try unset use var while xor yield',
    types: 'bool float int iterable mixed never object string void self parent',
    rules: [['<', /<<<[ \t]{0,9}(["']?)([A-Za-z_]\w{0,60})\1/y, { here: 2 }], ['$', /\$\w+/y, 'typ'], ['#', /#\[/y, '']] },
  lua: { line: ['--'], strs: [DQ, SQ], lits: 'true false nil', keys: 'and break do else elseif end for function goto if in local not or repeat return then until while',
    rules: [['-', /--\[(=*)\[/y, { k: 'com', end: (m) => `]${m[1]}]` }], ['[', /\[(=*)\[/y, { k: 'str', end: (m) => `]${m[1]}]` }]] },
  shell,
  powershell: { line: ['#'], block: ['<#', '#>'], spaced: true, loose: true, strs: [hole({ o: '"', c: '"', esc: '`', ml: true, twice: true }, '$(', ')'), { o: "'", c: "'", ml: true, twice: true }], word: /[A-Za-z_][\w-]*/y,
    keys: 'begin break catch class continue data do dynamicparam else elseif end enum exit filter finally for foreach from function hidden if in param process return static switch throw trap try until using while',
    rules: [['@', /@(["'])[ \t]{0,99}\r?\n/y, { k: 'str', end: (m) => `\n${m[1]}@` }], ['$', /\$(?:\{[^}\n]{0,200}\}|[A-Za-z_][\w:]*|[$?^])/y, 'typ'], ['$', /\$(?:true|false|null)\b/iy, 'num'], ['-', /-[A-Za-z]+/y, 'key'], ['[', /\[[A-Za-z][\w.]{0,200}(?:\[\])?\]/y, 'typ'], ['`', /`[^\n]/y, '']] },
  batch: { strs: [{ o: '"', c: '"' }], loose: true, lead: [[/@?rem(?![^\s])[^\n]*/iy, 'com'], [/::[^\n]*/y, 'com'], [/:[\w-]+/y, 'fn']],
    keys: 'call cd choice cls copy defined del do echo else endlocal equ errorlevel exist exit for geq goto gtr if in leq lss md mkdir move neq not off on pause popd pushd rd ren rmdir set setlocal shift start title type',
    rules: [['%', /%(?:~?[\w~]{0,20}\d|%\w|[^%\s\n]{1,100}%)/y, 'typ'], ['!', /![^!\s]{1,100}!/y, 'typ']] },
  sql: { line: ['--'], block: ['/*', '*/'], loose: true, strs: [{ o: "'", c: "'", ml: true }, { o: '"', c: '"', ml: true, k: 'typ' }, { o: '`', c: '`', k: 'typ' }], keys: SQL_KEYS, types: SQL_TYPES, lits: TRUTH,
    rules: [['$', /\$\w{0,60}\$/y, { k: 'str', end: (m) => m[0] }], ['@:', /[@:][A-Za-z_]\w*/y, 'typ']] },
  css, scss: { ...css, line: ['//'] },
  json: { ...C_COM, strs: [DQ], lits: TRUTH, named: true },
  yaml: { line: ['#'], spaced: true, quoteSpaced: true, block2: true, strs: [all(DQ), { o: "'", c: "'", ml: true, twice: true }], lits: `${TRUTH} yes no on off ~`, word: /[A-Za-z_\u00aa-\uffff][\w.\u00aa-\uffff-]*/y, plainCall: true,
    lead: [[/(?:---|\.\.\.)(?!\S)/y, 'key'], [/%[^\n]*/y, 'key'], [/((?:-[ \t]{1,40}){0,20})((?:"[^"\n]{0,200}"|'[^'\n]{0,200}'|[^\s#:"'{}[\],&*!|>%@`-][^#:\n]{0,200}))(?=:(?:\s|$))/y, ['', 'key']]],
    rules: [['&*!', /[&*!][\w!./:-]+/y, 'typ']] },
  toml: { line: ['#'], strs: [LONG('"'), LONG("'", ''), DQ, { o: "'", c: "'" }], lits: 'true false inf nan',
    lead: [SECTION, [/(?:[\w.-]|"[^"\n]{0,99}"){1,200}(?=[ \t]{0,40}=)/y, 'key']], rules: [['0123456789', /\d{4}-\d\d-\d\d(?:[T ][\d:.]+)?(?:Z|[+-]\d\d:\d\d)?/y, 'num']] },
  ini: { strs: [{ o: '"', c: '"' }], quoteSpaced: true, loose: true, lits: `${TRUTH} yes no on off`, plainCall: true,
    lead: [[/[;#!][^\n]*/y, 'com'], SECTION, [/(?:export[ \t]{1,9})?[^\s=:#;[][^=:\n]{0,200}(?=[=:])/y, 'key']], rules: [VAR, [';', /;[^\n]*/y, 'com']] },
  make: { line: ['#'], strs: [DQ, SQ], quoteSpaced: true, keys: 'define endef else endif export ifdef ifeq ifndef ifneq include override unexport vpath', word: /[A-Za-z_.][\w.-]*/y,
    lead: [[/[A-Za-z_][\w.-]{0,100}(?=[ \t]{0,40}(?:[:?+!]{0,3}=))/y, 'typ'], [/[^\s:#="'@$-][^:#="'\n]{0,300}(?=:(?!=))/y, 'fn']],
    rules: [['$', /\$(?:\([^()\n]{0,200}\)|\{[^}\n]{0,200}\}|[^\s(){}])/y, 'typ'], ['\\', /\\[^\n]/y, '']] },
  docker: { line: ['#'], spaced: true, strs: [DQ, SQ], quoteSpaced: true, rules: [VAR], plainCall: true, word: /[A-Za-z_][\w.-]*/y,
    lead: [[/(?:add|arg|cmd|copy|entrypoint|env|expose|from|healthcheck|label|maintainer|onbuild|run|shell|stopsignal|user|volume|workdir)(?!\S)/iy, 'key']] },
  cmake: { line: ['#'], strs: [all(DQ)], loose: true, lits: 'on off true false', word: /[A-Za-z_][\w-]*/y,
    keys: 'if elseif else endif foreach endforeach while endwhile function endfunction macro endmacro return break continue include and or not strequal matches version_less version_greater version_equal defined exists',
    rules: [['#', /#\[(=*)\[/y, { k: 'com', end: (m) => `]${m[1]}]` }], ['[', /\[(=*)\[/y, { k: 'str', end: (m) => `]${m[1]}]` }], ['$', /\$(?:ENV)?\{[^}\n]{0,200}\}/y, 'typ']] },
  html: { markup: true }, xml: { markup: true, xml: true }, phpfile: { markup: true, php: true },
  diff: { lines: [[/^(?:diff |index |new file|deleted file|similarity |rename |old mode|new mode|Only in )/, 'com'], [/^(?:\+\+\+|---)(?!\S)/, 'key'], [/^@@/, 'fn'], [/^[+>]/, 'str'], [/^[-<]/, 'tag']] },
  // A line of these is enough for a language a person meets now and then.
  dart: { ...C_COM, strs: [LONG('"'), LONG("'"), DQ, SQ], caps: true, lits: TRUTH, rules: [AT], keys: `${JS_KEYS} abstract dynamic enum extension external factory final implements late library mixin operator part required rethrow sealed show hide typedef`, types: 'bool double int num String void' },
  scala: { ...C_COM, nest: true, strs: [LONG('"', ''), DQ], caps: true, lits: TRUTH, rules: [AT], keys: 'abstract case catch class def do else enum extends extension final finally for given if implicit import lazy match new object override package private protected return sealed super then this throw trait try type using val var while with yield' },
  groovy: { ...C_COM, strs: [LONG('"'), LONG("'"), hole(DQ, '${'), SQ], caps: true, keys: `${JAVA_KEYS} as def in trait`, types: 'boolean byte char double float int long short void', lits: TRUTH, rules: [AT] },
  zig: { line: ['//'], strs: [DQ, SQ], lits: `${TRUTH} undefined`, rules: [['@', /@\w+/y, 'fn'], ['\\', /\\\\[^\n]*/y, 'str']], keys: 'align and anytype asm break catch comptime const continue defer else enum errdefer error export extern fn for if inline noalias opaque or orelse packed pub return struct suspend switch test threadlocal try union unreachable usingnamespace var volatile while', types: 'bool void type anyerror usize isize u8 u16 u32 u64 i8 i16 i32 i64 f32 f64' },
  proto: { ...C_COM, strs: [DQ, SQ], lits: 'true false', keys: 'enum extend extensions import map message oneof option optional package public repeated required reserved returns rpc service stream syntax to', types: 'bool bytes double fixed32 fixed64 float int32 int64 sint32 sint64 string uint32 uint64' },
  graphql: { line: ['#'], strs: [LONG('"'), DQ], caps: true, lits: TRUTH, rules: [AT, VAR], keys: 'directive enum extend fragment implements input interface mutation on query scalar schema subscription type union' },
  hcl: { line: ['#', '//'], block: ['/*', '*/'], strs: [hole(DQ, '${')], lits: TRUTH, rules: [['<', /<<-?([A-Za-z_]\w{0,60})/y, { here: 1 }]], keys: 'data dynamic for for_each if in locals module moved output provider resource terraform variable', types: 'any bool list map number object set string' },
  r: { line: ['#'], strs: [all(DQ), all(SQ)], lits: 'TRUE FALSE NULL NA NaN Inf', word: /[A-Za-z_.][\w.]*/y, keys: 'break else for function if in library next repeat require return while' },
  perl: { line: ['#'], spaced: true, strs: [all(DQ), all(SQ)], rules: [['$@%', /[$@%]\w+/y, 'typ']], keys: 'and cmp die do each else elsif eq foreach for if keys last local my ne next no not or our package print push require return shift sub unless until use while' },
};
for (const L of Object.values(TABLE)) {
  L.key = words(L.keys || ''); L.typ = words(L.types || ''); L.lit = words(L.lits || '');
  L.strs ||= []; L.rules ||= []; L.lead ||= []; L.line ||= [];
}

const EXT = {};
for (const [lang, exts] of Object.entries({
  c: 'c h m', cpp: 'cc cpp cxx c++ hh hpp hxx h++ ino ipp inl mm cu cuh cl glsl hlsl vert frag', csharp: 'cs csx', java: 'java', kotlin: 'kt kts', swift: 'swift', go: 'go', rust: 'rs',
  js: 'js jsx mjs cjs es6', ts: 'ts mts cts', tsx: 'tsx', python: 'py pyw pyi pyx gyp', ruby: 'rb rake gemspec ru podspec', phpfile: 'php phtml php5', lua: 'lua', shell: 'sh bash zsh ksh fish command bats',
  powershell: 'ps1 psm1 psd1', batch: 'bat cmd', sql: 'sql ddl dml psql', html: 'html htm xhtml vue svelte astro', xml: 'xml svg xsd xsl xslt rss atom plist csproj vbproj fsproj props targets xaml wsdl resx kml gpx config nuspec manifest storyboard xib',
  css: 'css', scss: 'scss sass less', json: 'json jsonc json5 jsonl ndjson geojson webmanifest ipynb map har', yaml: 'yaml yml', toml: 'toml', ini: 'ini cfg conf cnf properties env editorconfig desktop service reg inf url',
  diff: 'diff patch rej', make: 'mk mak make', docker: 'dockerfile containerfile', cmake: 'cmake', dart: 'dart', scala: 'scala sc sbt', groovy: 'groovy gradle', zig: 'zig', proto: 'proto', graphql: 'graphql gql', hcl: 'tf tfvars hcl', r: 'r', perl: 'pl pm',
})) for (const e of exts.split(' ')) EXT[e] = lang;
const NAMES = { makefile: 'make', gnumakefile: 'make', dockerfile: 'docker', containerfile: 'docker', 'cmakelists.txt': 'cmake', 'cmakecache.txt': 'ini', gemfile: 'ruby', rakefile: 'ruby', podfile: 'ruby', vagrantfile: 'ruby', brewfile: 'ruby', fastfile: 'ruby',
  jenkinsfile: 'groovy', 'go.mod': 'go', 'cargo.lock': 'toml', 'poetry.lock': 'toml', 'uv.lock': 'toml', pipfile: 'toml', 'composer.lock': 'json', '.babelrc': 'json', '.eslintrc': 'json', '.prettierrc': 'json', '.clang-format': 'yaml', '.clang-tidy': 'yaml',
  '.bashrc': 'shell', '.bash_profile': 'shell', '.bash_aliases': 'shell', '.profile': 'shell', '.zshrc': 'shell', '.zshenv': 'shell', '.zprofile': 'shell', pkgbuild: 'shell', '.gitconfig': 'ini', '.gitmodules': 'ini', '.editorconfig': 'ini', '.gitignore': 'ini', '.dockerignore': 'ini', '.gitattributes': 'ini' };
// The words people write after ``` that are not a file extension.
const FENCE = { 'c#': 'csharp', 'f#': '', golang: 'go', javascript: 'js', typescript: 'ts', node: 'js', py3: 'python', console: 'shell', 'shell-session': 'shell', pwsh: 'powershell', dos: 'batch', yml: 'yaml', dotenv: 'ini', makefile: 'make', terraform: 'hcl', 'objective-c': 'c', objc: 'c', csproj: 'xml', postgresql: 'sql', mysql: 'sql', sqlite: 'sql', php: 'php' };
const own = (o, k) => (Object.hasOwn(o, k) ? o[k] : '');

/** The language of a file by its name (a path is fine), '' when it is not known: then all is plain. */
export function langOf(name) {
  const n = String(name || '').split(/[\\/]/).pop().toLowerCase();
  if (own(NAMES, n)) return own(NAMES, n);
  if (/^\.env(\.|$)/.test(n)) return 'ini';
  if (/^(dockerfile|containerfile|makefile)\./.test(n)) return own(NAMES, n.slice(0, n.indexOf('.')));
  const dot = n.lastIndexOf('.');
  return dot < 0 ? '' : own(EXT, n.slice(dot + 1));
}

/** The language of a fenced block in Markdown by the word after its ``` ("python", "c++", "sh"). */
export function langOfFence(word) {
  const w = (/^[^\s{,:]+/.exec(String(word || '').trim().toLowerCase()) || [''])[0].slice(0, 40);
  return own(FENCE, w) || (Object.hasOwn(TABLE, w) ? w : own(EXT, w));
}

export function highlight(text, lang) {
  text = String(text ?? '');
  const out = writer(text), L = Object.hasOwn(TABLE, lang || '') ? TABLE[lang] : null;
  if (!L) out.put(text.length, '');
  else if (L.lines) byLine(text, L, out);
  else if (L.markup) markup(text, L, out);
  else code(text, 0, text.length, L, out);
  return out.end();
}

/** Takes the text in order, put(end, kind) at a time, and cuts it into lines and pieces. */
function writer(text) {
  const lines = [], known = new Map();
  let line = [], at = 0, pos = 0, kind = '', nl = text.indexOf('\n');
  const cut = (end) => {
    const e = kind && text[end] === '\n' && end > at && text[end - 1] === '\r' ? end - 1 : end;
    if (e > at) line.push({ s: text.slice(at, e), k: kind });
    if (e < end) line.push({ s: '\r', k: '' });
    at = end;
  };
  return {
    put(end, k) {
      if (end <= pos) return;
      if (k !== kind) { cut(pos); kind = k; }
      while (nl >= 0 && nl < end) {
        cut(nl);
        lines.push(line); line = []; at = nl + 1;
        nl = text.indexOf('\n', at);
      }
      pos = end;
    },
    end() { cut(text.length); lines.push(line); return lines; },
    /** The next place of a string (or a global pattern) at or after i, or -1. Each part of the text is
     * searched once for each needle, however often the question is asked. */
    find(needle, i) {
      const last = known.get(needle);
      if (last && last.from <= i && (last.at < 0 || last.at >= i)) return last.at;
      let found;
      if (typeof needle === 'string') found = text.indexOf(needle, i);
      else { needle.lastIndex = i; found = needle.exec(text)?.index ?? -1; }
      known.set(needle, { from: i, at: found });
      return found;
    },
  };
}

function byLine(text, L, out) {
  for (let i = 0; i < text.length;) {
    const nl = text.indexOf('\n', i), end = nl < 0 ? text.length : nl + 1;
    const head = text.slice(i, i + 20);
    out.put(end, (L.lines.find(([re]) => re.test(head)) || [])[1] || '');
    i = end;
  }
}

const isSpace = (ch) => ch === ' ' || ch === '\t' || ch === '\r' || ch === '\f' || ch === '\u00a0';
const NUMBER = /0[xXbBoO](?:'?[\da-fA-F_])+\w*|\d[\d_]*(?:'\d{3})*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[\w%]*/y;
const WORD = /[A-Za-z_$\u00aa-\uffff][\w$\u00aa-\uffff]*/y;
const TAG_OPEN = /<(?=>|[A-Za-z_$][\w$.:-]{0,100}(?:[\s/>]|$))(?!\w{1,100}\s{1,9}extends\b)/y;
const TAG_NAME = /[A-Za-z_$\u00aa-\uffff][\w$.:\u00aa-\uffff-]*/y;

function code(text, from, to, L, out) {
  const stack = [];                 // what is open: a string, a hole in one, a JSX tag, its children
  let i = from, first = true, val = false, deep = 0, noRegex = -1, noted = null, here = [], fold = -1, indent = 0;
  const put = (end, k) => { i = Math.min(end, to); out.put(i, k); };
  const test = (re) => { re.lastIndex = i; const m = re.exec(text); return m && i + m[0].length <= to ? m : null; };
  const until = (needle, k, skip = 0) => { const e = out.find(needle, i + skip); put(e < 0 ? to : e + needle.length, k); };
  const lineEnd = () => { const e = out.find('\n', i); return e < 0 ? to : Math.min(e, to); };

  /** Does a line of the text hold this word alone? Asked before a here-document swallows the rest. */
  const closes = (tag) => (noted ||= new Set(text.slice(from, to).split('\n').map((l) => l.trim().replace(/;$/, '')))).has(tag);

  function act(m, what) {
    const end = i + m[0].length;
    if (typeof what === 'string') { put(end, what); val = what !== '' && what !== 'com' && what !== 'key'; return; }
    if (Array.isArray(what)) { m.slice(1).forEach((s, n) => put(i + (s || '').length, what[n])); val = true; return; }
    if (what.open) { put(end, 'str'); stack.push({ m: 'str', r: what.open }); return; }
    if (what.here) { put(end, 'str'); if (closes(m[what.here])) here.push(m[what.here]); val = true; return; }
    until(what.end(m), what.k, m[0].length);
    val = what.k === 'str' || val;
  }

  /** The lines of a here-document, up to its closing word. */
  function hereBody() {
    while (here.length && i < to) {
      const e = lineEnd(), line = text.slice(i, e).trim().replace(/;$/, '');
      if (line === here[0]) here.shift();
      put(e + 1, 'str');
    }
    here = [];
  }

  /** YAML's | and >: every following line that is deeper than the one that opened it. */
  function folded() {
    while (i < to) {
      const e = lineEnd();
      let j = i;
      while (j < e && text[j] === ' ') j++;
      const blank = j === e || (text[j] === '\r' && j + 1 === e);
      if (!blank && j - i <= fold) break;
      put(e + 1, 'str');
    }
    fold = -1;
  }

  function string({ c, esc, ml, twice, hole: h, k = 'str' }) {
    let j = i;
    for (; j < to; j++) {
      const ch = text[j];
      if (h && ch === h[0][0] && text.startsWith(h[0], j)) {
        put(j, k); put(j + h[0].length, '');
        stack.push({ m: 'hole', open: h[1] === ')' ? '(' : '{', close: h[1], d: 0 });
        val = false;
        return;
      }
      if (esc && ch === esc) { j += text[j + 1] === '\r' && text[j + 2] === '\n' ? 2 : 1; continue; }
      if (ch === c[0] && text.startsWith(c, j)) {
        if (twice && text[j + 1] === c) { j++; continue; }
        j += c.length;
        break;
      }
      if (ch === '\n' && !ml) break;
    }
    put(j, k); stack.pop(); val = true;
  }

  function regexEnd() {
    let inside = false;
    for (let j = i + 1; j < to; j++) {
      const ch = text[j];
      if (ch === '\n') { noRegex = j; return -1; }
      if (ch === '\\') { if (text[j + 1] !== '\n') j++; }
      else if (ch === '[') inside = true;
      else if (ch === ']') inside = false;
      else if (ch === '/' && !inside) { j++; while (j < to && /[a-z]/.test(text[j])) j++; return j; }
    }
    noRegex = to;
    return -1;
  }

  function jsx(f) {
    const ch = text[i];
    if (f.m === 'kids') {
      if (ch === '{') { put(i + 1, ''); stack.push({ m: 'hole', open: '{', close: '}', d: 0 }); val = false; }
      else if (ch === '<') tag();
      else { const m = test(/[^<{]+/y); put(m ? i + m[0].length : to, ''); }
      return;
    }
    let m;
    if (ch === '>') { put(i + 1, ''); stack.pop(); if (f.closing) stack.pop(); else stack.push({ m: 'kids' }); val = true; }
    else if (ch === '/' && text[i + 1] === '>') { put(i + 2, ''); stack.pop(); val = true; }
    else if (ch === '{') { put(i + 1, ''); stack.push({ m: 'hole', open: '{', close: '}', d: 0 }); val = false; }
    else if (ch === '"' || ch === "'") until(ch, 'str', 1);
    else if ((m = test(TAG_NAME))) put(i + m[0].length, 'fn');
    else put(i + 1, '');
  }

  function tag() {
    const closing = text[i + 1] === '/';
    put(i + (closing ? 2 : 1), '');
    const m = test(TAG_NAME);
    if (m) put(i + m[0].length, 'tag');
    stack.push({ m: 'tag', closing });
  }

  function word(m) {
    const w = m[0], low = L.loose ? w.toLowerCase() : w, next = text[i + w.length];
    const k = L.key.has(low) ? 'key' : L.lit.has(low) ? 'num' : L.typ.has(low) ? 'typ'
      : L.css ? cssWord(w) : next === '(' && !L.plainCall ? 'fn' : L.caps && /^[A-Z]/.test(w) && /[a-z]/.test(w) ? 'typ' : '';
    val = k !== 'key' || w === 'this' || w === 'super';
    put(i + w.length, k);
  }

  // In a rule's block a word before ":" is a property; outside one a bare word is an element.
  const cssWord = (w) => (text[i + w.length] === '(' ? 'fn' : deep ? (colon(i + w.length) ? 'key' : '') : 'tag');
  const colon = (j) => { while (text[j] === ' ' && j < i + 200) j++; return text[j] === ':'; };

  while (i < to) {
    const f = stack[stack.length - 1];
    if (f?.m === 'str') { string(f.r); continue; }
    if (f && f.m !== 'hole') { jsx(f); continue; }
    const ch = text[i];
    if (ch === '\n') {
      put(i + 1, ''); first = true;
      if (here.length) hereBody();
      if (fold >= 0) folded();
      continue;
    }
    if (isSpace(ch)) { let j = i + 1; while (j < to && isSpace(text[j])) j++; put(j, ''); continue; }
    let m;
    if (first) {
      first = false; val = false;
      if (L.block2) { indent = 0; while (text[i - indent - 1] === ' ') indent++; }
      const hit = L.lead.find(([re]) => (m = test(re)));
      if (hit) { act(m, hit[1]); continue; }
    }
    const before = i > from ? text[i - 1] : '\n';
    const free = /[\s;|&(){}[\],=:]/.test(before);
    const rule = L.rules.find(([chars, re]) => chars.includes(ch) && (m = test(re)));
    if (rule) { act(m, rule[2]); continue; }
    if (L.line.some((o) => ch === o[0] && text.startsWith(o, i)) && (!L.spaced || free)) { put(lineEnd(), 'com'); continue; }
    if (L.block && ch === L.block[0][0] && text.startsWith(L.block[0], i)) {
      if (L.nest) nested(); else until(L.block[1], 'com', L.block[0].length);
      continue;
    }
    const s = L.strs.find((r) => ch === r.o[0] && text.startsWith(r.o, i));
    if (s && (!L.quoteSpaced || free)) {
      const named = L.named && isName(s);
      put(i + s.o.length, named ? 'key' : s.k || 'str');
      stack.push({ m: 'str', r: named ? { ...s, k: 'key' } : s });
      continue;
    }
    if (L.regex && ch === '/' && !val && i > noRegex) {
      const e = regexEnd();
      if (e > 0) { put(e, 'str'); val = true; continue; }
    }
    if (L.jsx && ch === '<' && !val && test(TAG_OPEN)) { tag(); continue; }
    if ((ch >= '0' && ch <= '9') || (ch === '.' && text[i + 1] >= '0' && text[i + 1] <= '9' && !val)) {
      if (ch === '.') put(i + 1, 'num');
      if ((m = test(NUMBER))) { put(i + m[0].length, 'num'); val = true; continue; }
      put(i + 1, 'num');
      continue;
    }
    if ((m = test(L.word || WORD))) { word(m); continue; }
    if (L.block2 && (ch === '|' || ch === '>') && free && test(/[|>][+\-\d]{0,3}[ \t]{0,40}(?:#[^\n]*)?\r?(?=\n)/y)) { fold = indent; put(i + 1, 'key'); continue; }
    if (f) {
      if (ch === f.open) f.d++;
      else if (ch === f.close && f.d-- === 0) { stack.pop(); put(i + 1, ''); val = true; continue; }
    }
    if (ch === '{') deep++; else if (ch === '}') deep = Math.max(0, deep - 1);
    put(i + (text.codePointAt(i) > 0xffff ? 2 : 1), '');
    val = ch === ')' || ch === ']' || ch === '}';
  }
  out.put(to, '');

  function nested() {
    let j = i + 2, d = 1;
    for (; j < to && d; j++) {
      if (text[j] === '/' && text[j + 1] === '*') { d++; j++; } else if (text[j] === '*' && text[j + 1] === '/') { d--; j++; }
    }
    put(j, 'com');
  }

  /** JSON: is this string the name of a value, that is, does ":" follow it? */
  function isName(r) {
    let j = i + 1;
    while (j < to && text[j] !== r.c && text[j] !== '\n') j += text[j] === '\\' ? 2 : 1;
    if (text[j] !== r.c) return false;
    j++;
    while (j < to && isSpace(text[j])) j++;
    return text[j] === ':';
  }
}

const RAW_END = { script: /<\/script/gi, style: /<\/style/gi };
const PHP_END = '?>';

/** HTML, XML and SVG; the script and style of a page, and the code of a PHP file, in their own colours. */
function markup(text, L, out) {
  const to = text.length;
  let i = 0;
  const put = (end, k) => { i = Math.min(end, to); out.put(i, k); };
  const until = (needle, k) => { const e = out.find(needle, i); put(e < 0 ? to : e + needle.length, k); };
  const test = (re) => { re.lastIndex = i; return re.exec(text); };
  const inner = (end, lang) => { code(text, i, end < 0 ? to : end, TABLE[lang], out); i = end < 0 ? to : end; };
  const php = () => {
    const m = L.php && text[i] === '<' && test(/<\?(?:php\b|=)?/iy);
    if (!m) return false;
    put(i + m[0].length, 'key');
    inner(out.find(PHP_END, i), 'php');
    put(i + 2, 'key');
    return true;
  };
  if (L.php && !text.includes('<?')) { inner(to, 'php'); return; }
  while (i < to) {
    const ch = text[i];
    let m;
    if (ch === '&' && (m = test(/&#?\w{1,30};/y))) { put(i + m[0].length, 'num'); continue; }
    if (ch !== '<') { m = test(/[&]?[^<&]*/y); put(i + Math.max(1, m[0].length), ''); continue; }
    if (php()) continue;
    if (text.startsWith('<!--', i)) { until('-->', 'com'); continue; }
    if (text.startsWith('<![CDATA[', i)) { put(i + 9, 'key'); const e = out.find(']]>', i); put(e < 0 ? to : e, ''); put(i + 3, 'key'); continue; }
    if (text[i + 1] === '!' || text[i + 1] === '?') { until('>', 'key'); continue; }
    m = test(/<\/?([A-Za-z_\u00aa-\uffff][\w.:\u00aa-\uffff-]*)/y);
    if (!m) { put(i + 1, ''); continue; }
    const name = m[1].toLowerCase(), closing = text[i + 1] === '/';
    put(i + (closing ? 2 : 1), ''); put(i + m[1].length, 'tag');
    let empty = false;
    while (i < to && text[i] !== '>') {
      const a = text[i];
      if (a === '<') { if (php()) continue; break; }        // a tag that never closed: the next one starts here
      empty = a === '/';
      if (a === '"' || a === "'") { const e = out.find(a, i + 1); put(e < 0 ? to : e + 1, 'str'); } else if ((m = test(/[^\s"'<>/=]+/y))) put(i + m[0].length, 'fn');
      else put(i + 1, '');
    }
    if (text[i] === '>') put(i + 1, '');
    if (!closing && !empty && !L.xml && Object.hasOwn(RAW_END, name)) inner(out.find(RAW_END[name], i), name === 'style' ? 'css' : 'tsx');
  }
}
