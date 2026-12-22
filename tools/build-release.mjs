import {
    chmodSync,
    cpSync,
    existsSync,
    mkdirSync,
    readFileSync,
    readdirSync,
    realpathSync,
    renameSync,
    rmSync,
    statSync,
    writeFileSync,
} from "node:fs";
import {basename, dirname, join} from "node:path";
import {fileURLToPath} from "node:url";

const projectSlug = "m9a";
const releaseArtifactName = "M9A";

// --- GUI type registry (extensible for future GUIs) ---

const GUI_TYPES = {
    mfaa: {
        suffix: "MFAA",
        runtimeDir: "mfaa",
        entrypointCandidates: (platform) =>
            platform.startsWith("win-")
                ? [
                      "MFAAvalonia.exe",
                      "MFAAvalonia",
                  ]
                : [
                      "MFAAvalonia",
                      "MFAAvalonia.exe",
                  ],
        flatLayout: true,
        modifyInterface(iface) {
            return iface;
        },
    },
    mxu: {
        suffix: "MXU",
        runtimeDir: "mxu",
        entrypointCandidates: (platform) =>
            platform.startsWith("win-")
                ? [
                      "mxu.exe",
                      "mxu",
                  ]
                : [
                      "mxu",
                      "mxu.exe",
                  ],
        flatLayout: false,
        modifyInterface(iface) {
            const modified = {...iface};
            // M9A publishes the MXU build as its own MirrorChyan product; the id is agreed with
            // MirrorChyan rather than derived, so it is stated here.
            modified.mirrorchyan_rid = "M9A-MXU";
            // Deliberately no agent override: prepareReleaseInterface already sets the
            // platform-correct command (the bundled interpreter running agent/main.py), and
            // MXU resolves relative child_exec paths against the project root on its own.
            return modified;
        },
    },
};

function main() {
    const dryRun = process.argv.includes("--dry-run");
    const releaseTagOverride = commandLineValue("--release-tag");
    mkdirSync("dist", {recursive: true});
    // The release workflow archives every dist/package-*, so a package left over from an earlier run
    // (a GUI that has since been disabled, for example) would be published again.
    for (const entry of readdirSync("dist", {withFileTypes: true})) {
        if (entry.isDirectory() && entry.name.startsWith("package-")) {
            rmSync(join("dist", entry.name), {recursive: true, force: true});
        }
    }

    const project = readJson("maa-project.json");
    const interfaceJson = readJson("interface.json");
    if (interfaceJson.name !== projectSlug) {
        throw new Error("interface.json name must match release artifact slug");
    }

    const sourceVersion = String(interfaceJson.version ?? "");
    if (!isReleaseVersion(sourceVersion)) {
        throw new Error("interface.json version must be a release tag such as v0.1.0");
    }

    const releaseTag = releaseTagOverride ?? detectReleaseTag();
    if (!dryRun && !releaseTag) {
        throw new Error("release build requires a SemVer Git tag such as v0.1.0");
    }

    const version = releaseTag ?? sourceVersion;
    if (!isReleaseVersion(version)) {
        throw new Error("release tag must be a SemVer tag such as v0.1.0");
    }

    const runtimePlatform = detectRuntimePlatform();

    const enabledGuis = [];
    if (project.runtime?.mfa?.enabled !== false) {
        enabledGuis.push("mfaa");
    }
    if (project.runtime?.mxu?.enabled) {
        enabledGuis.push("mxu");
    }

    if (enabledGuis.length === 0) {
        throw new Error("no GUI runtime enabled in maa-project.json");
    }

    for (const path of [
        ...(typeof interfaceJson.icon === "string" ? [interfaceJson.icon] : []),
        ...interfaceResourcePaths(interfaceJson.resource),
        ...strings(interfaceJson.import),
        ...interfaceLanguagePaths(interfaceJson.languages),
        ...welcomeNoticePaths(interfaceJson, readJson),
    ]) {
        if (path.includes("\\")) {
            throw new Error(`release paths must use forward slashes: ${path}`);
        }
        if (!isProjectRelativePath(path)) {
            throw new Error(`release paths must stay within the project root: ${path}`);
        }
        const relativePath = path.startsWith("./") ? path.slice(2) : path;
        if (!existsSync(relativePath)) {
            throw new Error(`release referenced path does not exist: ${path}`);
        }
    }

    const artifacts = [];

    for (const guiKey of enabledGuis) {
        const gui = GUI_TYPES[guiKey];
        console.log(`\n--- Building ${gui.suffix} package ---`);
        const packagePaths = releasePackagePaths(interfaceJson, guiKey);

        const guiInterface = releaseGuiInterface(guiKey, interfaceJson, version, runtimePlatform);

        if (!dryRun) {
            const guiPath = guiRuntimePath(gui.runtimeDir, runtimePlatform);
            if (!existsSync(guiPath)) {
                console.warn(`[WARN] ${gui.suffix} runtime not found at ${guiPath}, skipping.`);
                continue;
            }
            for (const path of packagePaths) {
                if (!existsSync(path)) {
                    throw new Error(`release package path is missing: ${path}`);
                }
            }
            if (packageHasAgent(interfaceJson)) {
                const pythonPath = pythonRuntimePath(runtimePlatform);
                if (!existsSync(pythonPath)) {
                    throw new Error(`release package path is missing: ${pythonPath}`);
                }
            }
            prepareReleasePackage(guiKey, gui, packagePaths, guiInterface, runtimePlatform);
            smokeReleasePackage(gui, `dist/package-${guiKey}`, packagePaths, runtimePlatform);
        }

        // The extension must match what release.yml actually publishes: macOS MXU ships as a
        // dmg produced by tools/macos-app-bundle.mjs; every other target stays an archive.
        const releaseTargets = [
            [
                "win",
                "x86_64",
                "zip",
            ],
            [
                "win",
                "aarch64",
                "zip",
            ],
            [
                "linux",
                "x86_64",
                "tar.gz",
            ],
            [
                "linux",
                "aarch64",
                "tar.gz",
            ],
            [
                "macos",
                "x86_64",
                guiKey === "mxu" ? "dmg" : "tar.gz",
            ],
            [
                "macos",
                "aarch64",
                guiKey === "mxu" ? "dmg" : "tar.gz",
            ],
        ];
        for (const [
            os,
            arch,
            ext,
        ] of releaseTargets) {
            artifacts.push(`${releaseArtifactName}-${os}-${arch}-${version}-${gui.suffix}.${ext}`);
        }
    }

    // These names are a contract with the upload workflows (they match -win-/-linux-/-macos- and the
    // GUI suffix), so the check stays independent of the rendered target matrix: a target that does
    // not fit the convention has to fail here instead of publishing a name nothing else can match.
    const suffixPattern = enabledGuis.map((g) => GUI_TYPES[g].suffix).join("|");
    for (const artifact of artifacts) {
        if (
            !new RegExp(
                "^" +
                    escapeRegExp(releaseArtifactName) +
                    "-(win|linux|macos)-(x86_64|aarch64)-v.+-(" +
                    suffixPattern +
                    ")\\.(zip|tar\\.gz|dmg)$",
            ).test(artifact)
        ) {
            throw new Error(`invalid artifact name: ${artifact}`);
        }
        console.log(`[OK] artifact name: ${artifact}`);
    }

    if (!existsSync("runtimes")) {
        console.warn("[WARN] Runtime assets are not present yet; run pnpm sync:runtime before a real release.");
    }

    console.log(
        dryRun
            ? `[OK] release dry-run smoke check completed for ${projectSlug}`
            : `[OK] release build placeholder completed for ${projectSlug}`,
    );
}

function readJson(path) {
    return JSON.parse(readFileSync(path, "utf8"));
}

function writeJson(path, value) {
    writeFileSync(path, JSON.stringify(value, null, 4) + "\n", "utf8");
}

function strings(value) {
    return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
}

// A resource entry is either a path or an object whose path is one or more paths, so both shapes
// have to be walked here: the pre-build validation and the package smoke use the same list.
function interfaceResourcePaths(value) {
    if (!Array.isArray(value)) return [];
    return value.flatMap((item) => (typeof item === "string" ? [item] : isRecord(item) ? strings(item.path) : []));
}

// interface.json `languages` maps a language code to its translation file. If one of
// those files is missing from the package the client renders raw `$Key` strings.
function interfaceLanguagePaths(value) {
    return isRecord(value) ? Object.values(value).filter((item) => typeof item === "string") : [];
}

// `welcome` entries are i18n keys resolved through the language files, so the notice files they
// point at only surface after decoding every locale — the resource/import lists do not cover
// them, and a missing entry in releasePackagePaths would otherwise ship a package whose welcome
// page has nothing to show. `readLocale` lets the package smoke reuse this against packaged files.
function welcomeNoticePaths(interfaceJson, readLocale) {
    const entries = Array.isArray(interfaceJson.welcome) ? interfaceJson.welcome : [interfaceJson.welcome];
    const paths = [];
    for (const entry of entries) {
        if (typeof entry !== "string") continue;
        if (!entry.startsWith("$")) {
            paths.push(entry);
            continue;
        }
        for (const languagePath of interfaceLanguagePaths(interfaceJson.languages)) {
            const value = readLocale(languagePath)[entry.slice(1)];
            if (typeof value === "string") paths.push(value);
        }
    }
    // a literal entry may be a remote URL instead of a file, and nothing in the repo backs it
    return paths.filter((path) => !/^[A-Za-z][A-Za-z0-9+.-]*:/.test(path));
}

function isProjectRelativePath(path) {
    const stripped = path.startsWith("./") ? path.slice(2) : path;
    return (
        stripped !== "" &&
        stripped !== "." &&
        !stripped.startsWith("/") &&
        !/^[A-Za-z]:/.test(stripped) &&
        !stripped.split("/").includes("..")
    );
}

// A declared translation file under locales/ is already covered by shipping the whole directory.
function isLocalesPath(path) {
    const stripped = path.startsWith("./") ? path.slice(2) : path;
    return stripped === "locales" || stripped.startsWith("locales/");
}

function releasePackagePaths(interfaceJson, guiKey) {
    const paths = [
        "tasks",
        "resource",
        // welcome notice markdowns (PI `welcome` protocol), referenced from the language files as
        // $Welcome.<Index>; only projects that keep them in announcement/ ship the directory
        ...(existsSync("announcement") ? ["announcement"] : []),
        // locales 整个目录一起打包：interface 语言文件与 locales/agent 的 Agent 文案都放在这里
        ...(existsSync("locales") ? ["locales"] : []),
        // 声明在 locales/ 之外的译文不由上面的目录覆盖，仍按 languages 单独打包
        ...interfaceLanguagePaths(interfaceJson.languages).filter((path) => !isLocalesPath(path)),
    ];
    if (guiKey === "mfaa") {
        paths.push("runtimes", "libs/MaaAgentBinary", "plugins");
    }
    if (packageHasAgent(interfaceJson)) {
        paths.push("agent");
    }
    if (typeof interfaceJson.icon === "string" && interfaceJson.icon) {
        paths.push(interfaceJson.icon);
    }
    return paths;
}

function optionalPackagePaths() {
    return [
        "data",
        "README.md",
        "LICENSE",
        "CONTACT",
    ];
}

function packageHasAgent(interfaceJson) {
    return Array.isArray(interfaceJson.agent) && interfaceJson.agent.length > 0;
}

function prepareReleaseInterface(interfaceJson, version, runtimePlatform) {
    const releaseInterface = {...interfaceJson, version};
    delete releaseInterface.$schema;
    if (releaseInterface.icon === undefined && existsSync("logo.ico")) {
        releaseInterface.icon = "logo.ico";
    }
    if (packageHasAgent(interfaceJson)) {
        releaseInterface.agent = interfaceJson.agent.map((agent) =>
            isRecord(agent)
                ? {
                      ...agent,
                      child_exec: releaseAgentChildExec(runtimePlatform),
                      child_args: [
                          ...RELEASE_AGENT_CHILD_ARGS,
                      ],
                  }
                : agent,
        );
    }
    return releaseInterface;
}

// GUI tweaks always run on top of the per-platform release interface, so a GUI can never
// replace the platform-correct Agent command set up by prepareReleaseInterface.
function releaseGuiInterface(guiKey, interfaceJson, version, runtimePlatform) {
    const gui = GUI_TYPES[guiKey];
    if (!gui) {
        throw new Error(`unknown GUI runtime: ${guiKey}`);
    }
    return gui.modifyInterface(
        prepareReleaseInterface(interfaceJson, version, runtimePlatform),
        projectSlug,
        version,
        runtimePlatform,
    );
}

function prepareReleasePackage(guiKey, gui, packagePaths, interfaceJson, runtimePlatform) {
    const pkgDir = `dist/package-${guiKey}`;
    rmSync(pkgDir, {recursive: true, force: true});
    mkdirSync(pkgDir, {recursive: true});
    copyDirectoryContents(guiRuntimePath(gui.runtimeDir, runtimePlatform), pkgDir);
    renameGuiEntrypoint(gui, pkgDir, runtimePlatform);
    writeJson(join(pkgDir, "interface.json"), interfaceJson);
    if (existsSync("logo.ico")) {
        copyPath("logo.ico", join(pkgDir, "logo.ico"));
    }
    for (const path of packagePaths) {
        const options = path === "agent" ? {filter: shouldCopyAgentPath} : {};
        copyPath(path, join(pkgDir, path), options);
    }
    for (const path of optionalPackagePaths()) {
        if (existsSync(path)) {
            copyPath(path, join(pkgDir, path));
        }
    }
    if (packageHasAgent(interfaceJson)) {
        copyPath(pythonRuntimePath(runtimePlatform), join(pkgDir, "python"));
        stripAgentNativeRuntime(pkgDir);
    }
    if (!gui.flatLayout) {
        prepareMxuMaafwRuntime(pkgDir, runtimePlatform);
        removeFiles(pkgDir, (name) => name.toLowerCase().endsWith(".pdb"));
        // MXU never loads the debug, RPC or HTTP control units, the CLI or the Node bindings.
        removeFiles(join(pkgDir, "maafw"), isMxuMaafwExcludedName);
    }
    ensureClientNativePluginsDir(pkgDir, gui, runtimePlatform);
    // M9A ships the game-side registry helpers with Windows packages.
    if (runtimePlatform.startsWith("win-") && existsSync("tools/registry")) {
        copyDirectoryContents("tools/registry", pkgDir);
    }
    ensureUnixExecutablePermissions(pkgDir, runtimePlatform);
}

// The client packages already carry the same MaaFramework libraries (MFAA under
// runtimes/<platform>/native, MXU under maafw/, CLI shells flat at the package root), and the
// Agent reuses that copy through MAAFW_BINARY_PATH, so the bundled interpreter must not ship a
// second one (tens of MiB per package).
function stripAgentNativeRuntime(pkgDir) {
    const stripped = [];
    findAgentNativeRuntimes(join(pkgDir, "python"), (path) => {
        rmSync(path, {recursive: true, force: true});
        stripped.push(path);
    });
    if (stripped.length === 0) {
        // The package always gets a fresh copy of the interpreter, which the Agent dependencies were
        // installed into, so finding nothing means the wheel layout changed and the duplicate would
        // ship again unnoticed.
        throw new Error("release package path is missing: no bundled MaaFW native runtime under python/");
    }
}

// MaaFramework's PluginMgr treats a missing plugin directory as a failed library load and logs
// four ERR lines on every start; an existing but empty directory stays quiet. This is the load root
// the Agent and the GUI share.
function ensureClientNativePluginsDir(pkgDir, gui, runtimePlatform) {
    mkdirSync(join(clientNativeRuntimePath(pkgDir, gui, runtimePlatform), "plugins"), {recursive: true});
}

function clientNativeRuntimePath(root, gui, runtimePlatform) {
    return gui.flatLayout ? join(root, "runtimes", runtimePlatform, "native") : join(root, "maafw");
}

function isAgentNativeRuntimePath(path) {
    return (
        basename(path) === "bin" &&
        basename(dirname(path)) === "maa" &&
        basename(dirname(dirname(path))) === "site-packages"
    );
}

function findAgentNativeRuntimes(root, visit) {
    if (!existsSync(root)) return;
    walkDirectories(root, (path) => {
        if (isAgentNativeRuntimePath(path)) visit(path);
    });
}

function prepareMxuMaafwRuntime(pkgDir, runtimePlatform) {
    const maafwDest = join(pkgDir, "maafw");
    mkdirSync(maafwDest, {recursive: true});

    const nativeRuntime = join("runtimes", runtimePlatform, "native");
    if (!existsSync(nativeRuntime)) {
        throw new Error(`release package path is missing: ${nativeRuntime}`);
    }
    copyDirectoryContents(nativeRuntime, maafwDest);

    if (existsSync("libs/MaaAgentBinary")) {
        copyDirectoryContents("libs/MaaAgentBinary", join(maafwDest, "MaaAgentBinary"));
    }
}

function smokeReleasePackage(gui, root, packagePaths, runtimePlatform) {
    if (!existsSync(join(root, "interface.json"))) {
        throw new Error("release package smoke failed: interface.json is missing at package root");
    }
    const entrypoint = guiEntrypointName(runtimePlatform);
    if (!existsSync(join(root, entrypoint))) {
        throw new Error(`release package smoke failed: GUI entrypoint is missing: ${entrypoint}`);
    }
    for (const candidate of gui.entrypointCandidates(runtimePlatform)) {
        if (existsSync(join(root, candidate))) {
            throw new Error(`release package smoke failed: entrypoint must be renamed: ${candidate}`);
        }
    }
    if (existsSync(join(root, projectSlug, "interface.json"))) {
        throw new Error("release package smoke failed: package must not contain a top-level wrapper directory");
    }
    for (const path of packagePaths) {
        if (!existsSync(join(root, path))) {
            throw new Error(`release package smoke failed: package path is missing: ${path}`);
        }
    }
    for (const path of releaseDevPaths()) {
        if (existsSync(join(root, path))) {
            throw new Error(`release package smoke failed: package includes dev file: ${path}`);
        }
    }
    if (!gui.flatLayout) {
        if (!existsSync(join(root, "maafw"))) {
            throw new Error("release package smoke failed: MXU package is missing maafw");
        }
        for (const path of [
            "runtimes",
            "libs",
            "plugins",
        ]) {
            if (existsSync(join(root, path))) {
                throw new Error(`release package smoke failed: MXU package includes top-level ${path}`);
            }
        }
        const pdbFiles = [];
        walkFiles(root, (path, name) => {
            if (name.toLowerCase().endsWith(".pdb")) pdbFiles.push(path);
        });
        if (pdbFiles.length > 0) {
            throw new Error(`release package smoke failed: MXU package includes pdb files: ${pdbFiles.join(", ")}`);
        }
        const forbiddenMaafwFiles = [];
        walkFiles(join(root, "maafw"), (path, name) => {
            if (isMxuMaafwExcludedName(name)) forbiddenMaafwFiles.push(path);
        });
        if (forbiddenMaafwFiles.length > 0) {
            throw new Error(
                `release package smoke failed: MXU maafw includes excluded files: ${forbiddenMaafwFiles.join(", ")}`,
            );
        }
    }

    assertAgentNativeRuntimeStripped(root);
    assertClientNativeRuntime(root, gui, runtimePlatform);

    const packagedInterface = readJson(join(root, "interface.json"));
    if (!isRecord(packagedInterface)) {
        throw new Error("release package smoke failed: interface.json must be an object");
    }
    if (packagedInterface.$schema !== undefined) {
        throw new Error("release package smoke failed: package interface.json must not include $schema");
    }
    if (!isReleaseVersion(String(packagedInterface.version ?? ""))) {
        throw new Error("release package smoke failed: package interface.json version must be a release tag");
    }
    if (packageHasAgent(packagedInterface)) {
        const childExec = packagedInterface.agent[0]?.child_exec ?? releaseAgentChildExec(runtimePlatform);
        if (!existsSync(join(root, ...childExec.split("/")))) {
            throw new Error(`release package smoke failed: Agent Python entrypoint is missing: ${childExec}`);
        }
    }
    assertUnixExecutablePermissions(root, runtimePlatform);
    for (const path of [
        ...(typeof packagedInterface.icon === "string" ? [packagedInterface.icon] : []),
        ...interfaceResourcePaths(packagedInterface.resource),
        ...strings(packagedInterface.import),
        ...interfaceLanguagePaths(packagedInterface.languages),
        ...welcomeNoticePaths(packagedInterface, (languagePath) => readJson(join(root, languagePath))),
    ]) {
        if (path.includes("\\")) {
            throw new Error(`release package smoke failed: package path uses backslashes: ${path}`);
        }
        const relativePath = path.startsWith("./") ? path.slice(2) : path;
        if (!existsSync(join(root, relativePath))) {
            throw new Error(`release package smoke failed: referenced path is missing: ${path}`);
        }
    }
}

function assertAgentNativeRuntimeStripped(root) {
    const found = [];
    findAgentNativeRuntimes(join(root, "python"), (path) => found.push(path));
    if (found.length > 0) {
        throw new Error(
            "release package smoke failed: Agent must reuse the client MaaFW runtime, " +
                `but the bundled interpreter still ships one: ${found.join(", ")}`,
        );
    }
}

// MaaFramework names its libraries <name>.<dll|so|dylib> on every platform it ships, so the check
// matches the naming convention instead of listing platforms: a new platform cannot be forgotten
// here, and a rename fails the build instead of silently shipping a package without a runtime.
const CLIENT_RUNTIME_PATTERNS = [
    /^(lib)?maaframework\.(dll|so|dylib)$/i,
    /^(lib)?maaagentserver\.(dll|so|dylib)$/i,
];

function assertClientNativeRuntime(root, gui, runtimePlatform) {
    const nativeDir = clientNativeRuntimePath(root, gui, runtimePlatform);
    const entries = existsSync(nativeDir) ? readdirSync(nativeDir) : [];
    for (const pattern of CLIENT_RUNTIME_PATTERNS) {
        if (!entries.some((name) => pattern.test(name))) {
            throw new Error(`release package smoke failed: Agent native runtime is missing ${pattern} in ${nativeDir}`);
        }
    }
    if (!existsSync(join(nativeDir, "plugins"))) {
        throw new Error(`release package smoke failed: plugins directory is missing: ${join(nativeDir, "plugins")}`);
    }
}

function releaseDevPaths() {
    return [
        ".github",
        ".vscode",
        ".create-maa-project",
        ".venv",
        "cache",
        "debug",
        "package.json",
        "pnpm-lock.yaml",
        "pnpm-workspace.yaml",
        "maa-project.json",
        "tools/schema",
    ];
}

function copyPath(source, target, options = {}) {
    mkdirSync(dirname(target), {recursive: true});
    cpSync(source, target, {recursive: true, force: true, filter: options.filter});
}

function copyDirectoryContents(source, target) {
    mkdirSync(target, {recursive: true});
    for (const entry of readdirSync(source)) {
        copyPath(join(source, entry), join(target, entry));
    }
}

function shouldCopyAgentPath(source) {
    const name = basename(source).toLowerCase();
    return name !== "__pycache__" && !name.endsWith(".pyc") && !name.endsWith(".pyo");
}

// Windows hosts cannot represent Unix permission bits, so cross-building a non-Windows
// package there must skip the executable-bit checks instead of failing the smoke test.
function ensureUnixExecutablePermissions(root, runtimePlatform) {
    if (process.platform === "win32" || runtimePlatform.startsWith("win-")) return;
    for (const path of findUnixExecutableFiles(root)) {
        const mode = statSync(path).mode;
        chmodSync(path, mode | 0o755);
    }
}

function assertUnixExecutablePermissions(root, runtimePlatform) {
    if (process.platform === "win32" || runtimePlatform.startsWith("win-")) return;
    for (const path of findUnixExecutableFiles(root)) {
        if ((statSync(path).mode & 0o111) === 0) {
            throw new Error(`release package smoke failed: executable bit is missing: ${path}`);
        }
    }
}

function findUnixExecutableFiles(root) {
    const names = new Set([
        projectSlug,
        "MFAAvalonia",
        "mxu",
        "MaaPiCli",
        "MaaAgentServer",
        "maa-cli",
        "python",
        "python3",
    ]);
    const found = [];
    walkFiles(root, (path, name) => {
        if (names.has(name)) found.push(path);
    });
    return found;
}

function walkFiles(root, visit) {
    for (const entry of readdirSync(root, {withFileTypes: true})) {
        const path = join(root, entry.name);
        if (entry.isDirectory()) {
            walkFiles(path, visit);
        } else if (entry.isFile()) {
            visit(path, entry.name);
        }
    }
}

function walkDirectories(root, visit) {
    for (const entry of readdirSync(root, {withFileTypes: true})) {
        if (!entry.isDirectory()) continue;
        const path = join(root, entry.name);
        visit(path, entry.name);
        // visit may already have removed this directory (that is how the Agent native runtime is stripped)
        if (existsSync(path)) walkDirectories(path, visit);
    }
}

function isMxuMaafwExcludedName(name) {
    const lower = name.toLowerCase();
    return (
        lower.includes("maadbgcontrolunit") ||
        lower.includes("maathriftcontrolunit") ||
        lower.includes("maarpc") ||
        lower.includes("maahttp") ||
        lower.includes("maapicli") ||
        lower.endsWith(".node") ||
        lower.endsWith(".pdb")
    );
}

function removeFiles(root, shouldRemove) {
    walkFiles(root, (path, name) => {
        if (shouldRemove(name)) rmSync(path, {force: true});
    });
}

function guiRuntimePath(runtimeDir, runtimePlatform) {
    return join(".create-maa-project", "runtime", runtimeDir, runtimePlatform);
}

function pythonRuntimePath(runtimePlatform) {
    return join(".create-maa-project", "runtime", "python", runtimePlatform);
}

function guiEntrypointName(runtimePlatform) {
    return runtimePlatform.startsWith("win-") ? `${projectSlug}.exe` : projectSlug;
}

// MXU 2.10 moved the macOS build into mxu.app/Contents/MacOS/mxu. The release package keeps the
// flat portable layout (a bare executable outside a bundle is still a supported MXU deployment),
// so the binary is lifted out of the bundle and the bundle itself stays out of the package.
function renameGuiEntrypoint(gui, root, runtimePlatform) {
    const target = join(root, guiEntrypointName(runtimePlatform));
    for (const candidate of gui.entrypointCandidates(runtimePlatform)) {
        const source = join(root, candidate);
        if (existsSync(source)) {
            renameSync(source, target);
            return;
        }
        if (!runtimePlatform.startsWith("osx-")) continue;
        const bundleDir = join(root, `${candidate}.app`);
        const bundled = join(bundleDir, "Contents", "MacOS", candidate);
        if (existsSync(bundled)) {
            renameSync(bundled, target);
            rmSync(bundleDir, {recursive: true, force: true});
            return;
        }
    }
}

function detectRuntimePlatform() {
    const explicit = normalizeRuntimePlatform(process.env.CREATE_MAA_PROJECT_RUNTIME_PLATFORM ?? "");
    if (explicit) return explicit;
    const os =
        process.platform === "win32"
            ? "win"
            : process.platform === "darwin"
              ? "osx"
              : process.platform === "linux"
                ? "linux"
                : "";
    const arch = normalizeRuntimeArch(process.arch);
    const platform = os && arch ? `${os}-${arch}` : "";
    if (!platform) {
        throw new Error("release runtime platform could not be detected");
    }
    return platform;
}

function normalizeRuntimePlatform(value) {
    const normalized = String(value)
        .trim()
        .toLowerCase()
        .replace(/^windows/, "win")
        .replace(/^win32/, "win")
        .replace(/^darwin/, "osx")
        .replace(/^macos/, "osx")
        .replace(/x86_64/g, "x64")
        .replace(/amd64/g, "x64")
        .replace(/aarch64/g, "arm64")
        .replace(/_/g, "-");
    return /^(win|linux|osx)-(x64|arm64)$/.test(normalized) ? normalized : "";
}

function normalizeRuntimeArch(value) {
    if (value === "x64" || value === "x86_64" || value === "amd64") return "x64";
    if (value === "arm64" || value === "aarch64") return "arm64";
    return "";
}

// Every release package ships an embedded interpreter with the Agent dependencies
// preinstalled: Windows uses the python.org embeddable runtime, macOS and Linux use
// python-build-standalone. All of them live under `python/` at the package root.
function releaseAgentChildExec(runtimePlatform) {
    return runtimePlatform.startsWith("win-") ? "python/python.exe" : "python/bin/python3";
}

const RELEASE_AGENT_CHILD_ARGS = [
    "-u",
    "agent/main.py",
];

function isRecord(value) {
    return typeof value === "object" && value !== null && !Array.isArray(value);
}

function detectReleaseTag() {
    const refName = process.env.GITHUB_REF_NAME;
    if (typeof refName === "string" && refName.startsWith("v")) return refName;
    const ref = process.env.GITHUB_REF;
    return typeof ref === "string" && ref.startsWith("refs/tags/") ? ref.slice("refs/tags/".length) : undefined;
}

// Lets CI and local runs build a staging package without pushing a tag, the way the
// package-smoke workflow does.
function commandLineValue(name) {
    const index = process.argv.indexOf(name);
    if (index < 0) return undefined;
    const value = process.argv[index + 1];
    if (typeof value !== "string" || value.startsWith("--")) {
        throw new Error(`${name} requires a value`);
    }
    return value;
}

function isReleaseVersion(value) {
    return /^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$/.test(value);
}

function escapeRegExp(value) {
    return value.replace(/[.*+?^${|}()|[\]\\]/g, "\\$&");
}

function isMainModule() {
    if (!process.argv[1]) {
        return false;
    }
    try {
        return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url));
    } catch {
        return false;
    }
}

if (isMainModule()) {
    main();
}

export {releaseAgentChildExec, releaseGuiInterface};
