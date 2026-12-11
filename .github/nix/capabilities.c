/* Check capabilities before tests that otherwise omit unsupported cases. */
#include <stdio.h>
#include <ell/ell.h>

int main(void)
{
	int type;
	bool ok = true;

	/* MD4 is used directly by the tests; HMAC-MD4 is not needed. */
	for (type = L_CHECKSUM_MD4; type <= L_CHECKSUM_SHA3_512; type++) {
		if (l_checksum_is_supported(type, false) &&
				(type == L_CHECKSUM_MD4 ||
				l_checksum_is_supported(type, true)))
			continue;
		fprintf(stderr, "Missing checksum/HMAC capability %d\n", type);
		ok = false;
	}

	for (type = L_CIPHER_AES; type <= L_CIPHER_RC2_CBC; type++) {
		if (l_cipher_is_supported(type))
			continue;
		fprintf(stderr, "Missing cipher capability %d\n", type);
		ok = false;
	}

	for (type = L_AEAD_CIPHER_AES_CCM;
				type <= L_AEAD_CIPHER_AES_GCM; type++) {
		if (l_aead_cipher_is_supported(type))
			continue;
		fprintf(stderr, "Missing AEAD capability %d\n", type);
		ok = false;
	}

	if (!l_checksum_cmac_aes_supported() || !l_getrandom_is_supported() ||
			!l_key_is_supported(L_KEY_FEATURE_DH |
				L_KEY_FEATURE_RESTRICT |
				L_KEY_FEATURE_CRYPTO)) {
		fprintf(stderr, "Missing CMAC, getrandom, or key capability\n");
		ok = false;
	}

	return ok ? 0 : 1;
}
