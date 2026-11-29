import { registerHooks } from 'node:module';

if (typeof globalThis.__LOCAL_DEBUG__ === 'undefined') {
  globalThis.__LOCAL_DEBUG__ = false;
}

const EXTENSION_PATTERN = /\.(?:ts|js|mjs|json)$/i;
const TEST_ENV_TARGET_PATTERN = /\/frontend\/src\/lib\/.+\.ts(?:\?.*)?$/i;

registerHooks({
  resolve(specifier, context, nextResolve) {
    try {
      return nextResolve(specifier, context);
    } catch (err) {
      if (
        err?.code === 'ERR_MODULE_NOT_FOUND' &&
        specifier.startsWith('.') &&
        !EXTENSION_PATTERN.test(specifier)
      ) {
        return nextResolve(`${specifier}.ts`, context);
      }
      throw err;
    }
  },

  load(url, context, nextLoad) {
    const result = nextLoad(url, context);
    if (!url.startsWith('file:') || !TEST_ENV_TARGET_PATTERN.test(url) || result.source == null) {
      return result;
    }

    const source =
      typeof result.source === 'string'
        ? result.source
        : new TextDecoder().decode(result.source);

    if (!source.includes('import.meta.env')) {
      return result;
    }

    return {
      ...result,
      source: source.replaceAll('import.meta.env', '(globalThis.__TEST_ENV__ ?? {})'),
    };
  },
});
