#!/usr/bin/env node

/**
 * MCP Server for Bing Webmaster Tools
 *
 * Starts the Python server, installing its dependencies first. In order:
 *   1. a .venv next to this file (development checkouts)
 *   2. uv, which also provides a suitable Python if there is none
 *   3. a system Python 3.10+, with a virtualenv in the user's cache directory
 *
 * stdout carries the MCP protocol, so everything printed here goes to stderr.
 */

const { spawn, spawnSync } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');

const root = __dirname;
const isWindows = process.platform === 'win32';
const venvBin = isWindows ? 'Scripts/python.exe' : 'bin/python';

// The dependency list in pyproject.toml is the only copy.
function readDependencies() {
  const pyproject = fs.readFileSync(path.join(root, 'pyproject.toml'), 'utf8');
  const block = /^dependencies\s*=\s*\[(.*?)^\]/ms.exec(pyproject);
  if (!block) {
    throw new Error('No dependencies list found in pyproject.toml');
  }
  return [...block[1].matchAll(/^\s*"([^"]+)"/gm)].map((match) => match[1]);
}

function succeeds(command, args) {
  return spawnSync(command, args, { stdio: 'ignore' }).status === 0;
}

function findPython() {
  const candidates = isWindows
    ? [['py', ['-3']], ['python', []], ['python3', []]]
    : ['python3.13', 'python3.12', 'python3.11', 'python3.10', 'python3', 'python'].map((c) => [c, []]);
  const check = 'import sys; sys.exit(sys.version_info < (3, 10))';
  return candidates.find(([command, args]) => succeeds(command, [...args, '-c', check]));
}

function run(command, args) {
  // Child stdout is sent to our stderr (fd 2) to keep the protocol stream clean.
  const result = spawnSync(command, args, { stdio: ['ignore', 2, 2] });
  if (result.status !== 0) {
    throw new Error(`"${command} ${args.join(' ')}" failed`);
  }
}

// Returns the Python of a cached virtualenv that has the dependencies installed.
function cachedVenvPython(dependencies) {
  const found = findPython();
  if (!found) {
    throw new Error('Install uv (https://docs.astral.sh/uv/) or Python 3.10 or newer.');
  }
  const [command, prefix] = found;
  const interpreter = spawnSync(
    command,
    [...prefix, '-c', 'import sys; print(sys.executable, sys.version)'],
    { encoding: 'utf8' }
  ).stdout;
  const key = crypto
    .createHash('sha256')
    .update(JSON.stringify([dependencies, interpreter]))
    .digest('hex')
    .slice(0, 16);
  const cacheHome =
    process.env.XDG_CACHE_HOME ||
    (isWindows ? process.env.LOCALAPPDATA : null) ||
    path.join(os.homedir(), '.cache');
  const target = path.join(cacheHome, 'mcp-server-bing-webmaster', key);
  const python = path.join(target, venvBin);
  if (fs.existsSync(python)) {
    return python;
  }

  // Build beside the target and rename, so an interrupted install is never used.
  console.error('Installing Python dependencies (first run only)...');
  const staging = `${target}.${process.pid}`;
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.rmSync(staging, { recursive: true, force: true });
  try {
    run(command, [...prefix, '-m', 'venv', staging]);
    run(path.join(staging, venvBin), [
      '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', ...dependencies,
    ]);
    fs.renameSync(staging, target);
  } catch (error) {
    // Another process may have finished the same install first.
    if (!fs.existsSync(python)) {
      throw error;
    }
  } finally {
    fs.rmSync(staging, { recursive: true, force: true });
  }
  return python;
}

function serverCommand() {
  const serve = ['-m', 'mcp_server_bwt'];
  const localPython = path.join(root, '.venv', venvBin);
  if (fs.existsSync(localPython)) {
    return [localPython, serve];
  }
  const dependencies = readDependencies();
  if (succeeds('uv', ['--version'])) {
    const withDependencies = dependencies.flatMap((dependency) => ['--with', dependency]);
    return [
      'uv',
      // Below 3.14 so that uv does not pick a Python that dependencies have no wheels for yet.
      ['run', '--no-project', '--quiet', '--python', '>=3.10,<3.14', ...withDependencies, 'python', ...serve],
    ];
  }
  return [cachedVenvPython(dependencies), serve];
}

function main() {
  let command;
  let args;
  try {
    [command, args] = serverCommand();
  } catch (error) {
    console.error(`Failed to start MCP server: ${error.message}`);
    process.exit(1);
  }

  const child = spawn(command, args, { cwd: root, stdio: 'inherit' });

  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => child.kill(signal));
  }

  child.on('error', (error) => {
    console.error(`Failed to start MCP server: ${error.message}`);
    process.exit(1);
  });

  child.on('exit', (code, signal) => {
    process.exit(signal ? 1 : code || 0);
  });
}

if (require.main === module) {
  main();
}

module.exports = { readDependencies };
