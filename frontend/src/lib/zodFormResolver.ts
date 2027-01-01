import { zodResolver } from '@hookform/resolvers/zod'
import { config, ZodError, type ZodType } from 'zod'

// zod tries to compile its checks with eval; the site's content policy refuses that (HMS-R055), so do not try.
config({ jitless: true })

/**
 * zodResolver for zod 4 schemas.
 *
 * The installed @hookform/resolvers 3 looks for `error.errors`, which zod 4 renamed to `issues`. It then throws, so an
 * invalid form does nothing and shows no message. This hands it the issues under the old name.
 * Replace with the plain zodResolver once @hookform/resolvers is upgraded to 5.
 */
export const zodFormResolver = ((schema: ZodType) => zodResolver({
  parseAsync: (values: unknown) => schema.parseAsync(values).catch((error: unknown) => {
    throw error instanceof ZodError ? { errors: error.issues } : error
  }),
} as never)) as unknown as typeof zodResolver
