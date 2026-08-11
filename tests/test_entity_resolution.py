import unittest

from src.entity_resolution import EntityMention, EntityResolver, controlled_mentions


class EntityResolutionTests(unittest.TestCase):
    def setUp(self):
        self.entities, self.mappings, _ = EntityResolver().resolve(controlled_mentions())

    def names(self, value):
        return {entity.canonical_name for entity in self.entities if value in entity.aliases}

    def test_openai_variants_merge(self):
        self.assertEqual(len(self.names("OpenAI")), 1)
        self.assertEqual(len(self.names("Open AI")), 1)
        self.assertEqual(self.names("OpenAI"), self.names("openai"))

    def test_expected_canonical_count(self):
        self.assertEqual(len(self.entities), 6)

    def test_microsoft_variants_merge(self):
        self.assertEqual(self.names("Microsoft"), self.names("Microsoft Corp."))

    def test_apple_separation(self):
        self.assertNotEqual(self.names("Apple Inc."), self.names("Apple Records"))

    def test_amazon_aws_separation(self):
        self.assertNotEqual(self.names("Amazon"), self.names("Amazon Web Services"))

    def test_deterministic_output(self):
        first = EntityResolver().resolve(controlled_mentions())
        second = EntityResolver().resolve(controlled_mentions())
        self.assertEqual(first, second)

    def test_high_confidence_fuzzy_match(self):
        mentions = [
            EntityMention("Microsoft", "COMPANY", "https://example.com/1"),
            EntityMention("Microsof", "COMPANY", "https://example.com/2"),
        ]
        entities, mappings, _ = EntityResolver().resolve(mentions)
        self.assertEqual(len(entities), 1)
        fuzzy_mapping = next(item for item in mappings if item["original_name"] == "Microsof")
        self.assertEqual(fuzzy_mapping["method"], "fuzzy_high_confidence")

    def test_ambiguous_low_confidence_stays_separate(self):
        mentions = [
            EntityMention("Atlas", "COMPANY", "https://example.com/1"),
            EntityMention("Atlas Records", "COMPANY", "https://example.com/2"),
        ]
        entities, _, _ = EntityResolver().resolve(mentions)
        self.assertEqual(len(entities), 2)


if __name__ == "__main__":
    unittest.main()