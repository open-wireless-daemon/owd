#include <assert.h>
#include <ell/ell.h>
#include "src/nl80211util.h"
#include "src/ie.h"
#include "src/handshake.h"
#include "linux/nl80211.h"

static void test_parse_attrs(const void *data)
{
	struct l_genl_msg *msg = l_genl_msg_new(NL80211_CMD_NEW_INTERFACE);
	uint32_t ifindex = 1;
	uint32_t freq = 2;
	int ret;

	l_genl_msg_append_attr(msg, NL80211_ATTR_IFINDEX, 4, &ifindex);
	l_genl_msg_append_attr(msg, NL80211_ATTR_WIPHY_FREQ, 4, &freq);

	ret = nl80211_parse_attrs(msg, NL80211_ATTR_IFINDEX, &ifindex,
					NL80211_ATTR_WIPHY_FREQ, &freq,
					NL80211_ATTR_UNSPEC);
	l_genl_msg_unref(msg);
	assert(ret == 0);
}

static void test_parse_nested(const void *data)
{
	struct l_genl_msg *msg = l_genl_msg_new(NL80211_CMD_NEW_INTERFACE);
	uint32_t ifindex = 1;
	uint32_t freq = 2;
	uint8_t noise = 3;
	uint8_t noise_out;
	struct l_genl_attr nested;
	int ret;
	int ret_nested;

	l_genl_msg_append_attr(msg, NL80211_ATTR_IFINDEX, 4, &ifindex);
	l_genl_msg_append_attr(msg, NL80211_ATTR_WIPHY_FREQ, 4, &freq);

	l_genl_msg_enter_nested(msg, NL80211_ATTR_SURVEY_INFO);
	l_genl_msg_append_attr(msg, NL80211_SURVEY_INFO_NOISE, 1, &noise);
	l_genl_msg_leave_nested(msg);

	ret = nl80211_parse_attrs(msg, NL80211_ATTR_IFINDEX, &ifindex,
					NL80211_ATTR_WIPHY_FREQ, &freq,
					NL80211_ATTR_SURVEY_INFO, &nested,
					NL80211_ATTR_UNSPEC);
	ret_nested = nl80211_parse_nested(&nested, NL80211_ATTR_SURVEY_INFO,
					NL80211_SURVEY_INFO_NOISE, &noise_out,
					NL80211_ATTR_UNSPEC);
	l_genl_msg_unref(msg);
	assert(ret == 0);
	assert(ret_nested == 0);
	assert(noise_out == noise);
}

struct rsn_version_test {
	enum ie_rsn_akm_suite akm_suite;
	bool wpa_ie;
	bool sae_wpa_version_2;
	uint32_t wpa_version;
};

static const struct rsn_version_test rsn_version_wpa = {
	.akm_suite = IE_RSN_AKM_SUITE_PSK,
	.wpa_ie = true,
	.sae_wpa_version_2 = true,
	.wpa_version = NL80211_WPA_VERSION_1,
};

static const struct rsn_version_test rsn_version_psk = {
	.akm_suite = IE_RSN_AKM_SUITE_PSK,
	.sae_wpa_version_2 = true,
	.wpa_version = NL80211_WPA_VERSION_2,
};

static const struct rsn_version_test rsn_version_sae = {
	.akm_suite = IE_RSN_AKM_SUITE_SAE_SHA256,
	.wpa_version = NL80211_WPA_VERSION_3,
};

static const struct rsn_version_test rsn_version_sae_v2 = {
	.akm_suite = IE_RSN_AKM_SUITE_SAE_SHA256,
	.sae_wpa_version_2 = true,
	.wpa_version = NL80211_WPA_VERSION_2,
};

static const struct rsn_version_test rsn_version_ft_sae = {
	.akm_suite = IE_RSN_AKM_SUITE_FT_OVER_SAE_SHA256,
	.wpa_version = NL80211_WPA_VERSION_3,
};

static const struct rsn_version_test rsn_version_ft_sae_v2 = {
	.akm_suite = IE_RSN_AKM_SUITE_FT_OVER_SAE_SHA256,
	.sae_wpa_version_2 = true,
	.wpa_version = NL80211_WPA_VERSION_2,
};

static void test_rsn_wpa_version(const void *data)
{
	const struct rsn_version_test *test = data;
	struct l_genl_msg *msg = l_genl_msg_new(NL80211_CMD_CONNECT);
	struct handshake_state hs = {
		.pairwise_cipher = IE_RSN_CIPHER_SUITE_CCMP,
		.group_cipher = IE_RSN_CIPHER_SUITE_CCMP,
		.akm_suite = test->akm_suite,
		.wpa_ie = test->wpa_ie,
	};
	struct l_genl_attr attr;
	uint16_t type;
	uint16_t len;
	const void *value;
	uint32_t wpa_version = 0;

	nl80211_append_rsn_attributes(msg, &hs, test->sae_wpa_version_2);

	assert(l_genl_attr_init(&attr, msg));

	while (l_genl_attr_next(&attr, &type, &len, &value)) {
		if (type != NL80211_ATTR_WPA_VERSIONS)
			continue;

		assert(len == 4);
		wpa_version = l_get_u32(value);
	}

	l_genl_msg_unref(msg);
	assert(wpa_version == test->wpa_version);
}

int main(int argc, char *argv[])
{
	l_test_init(&argc, &argv);

	l_test_add("/nl80211util parse attrs", test_parse_attrs, NULL);
	l_test_add("/nl80211util parse nested", test_parse_nested, NULL);
	l_test_add("/nl80211util wpa version WPA", test_rsn_wpa_version,
						&rsn_version_wpa);
	l_test_add("/nl80211util wpa version PSK", test_rsn_wpa_version,
						&rsn_version_psk);
	l_test_add("/nl80211util wpa version SAE", test_rsn_wpa_version,
						&rsn_version_sae);
	l_test_add("/nl80211util wpa version SAE, version 2",
				test_rsn_wpa_version, &rsn_version_sae_v2);
	l_test_add("/nl80211util wpa version FT-SAE", test_rsn_wpa_version,
						&rsn_version_ft_sae);
	l_test_add("/nl80211util wpa version FT-SAE, version 2",
				test_rsn_wpa_version, &rsn_version_ft_sae_v2);

	return l_test_run();
}
