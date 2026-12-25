/** False in the production image (deploy/Dockerfile builds with VITE_PRODUCTION=1): the stand's demo accounts,
 *  its password window and its throwaway database are never advertised on a real login page. */
const env = (import.meta as unknown as {env?: Record<string, string | undefined>}).env
export const STAND = env?.VITE_PRODUCTION !== '1'
