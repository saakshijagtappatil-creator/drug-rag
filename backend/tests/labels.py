"""Builds small, made-up label files in the DailyMed format."""

from uuid import UUID

SET_ID = UUID("11111111-1111-4111-8111-111111111111")

INDICATIONS = """
<component><section>
  <code code="34067-9"/><title>1 INDICATIONS AND USAGE</title>
  <text><paragraph>Testamol treats test pain.</paragraph></text>
</section></component>
"""


def ingredient(unii: str, name: str, moiety: tuple[str, str] | None = None) -> str:
    inner = (
        f'<activeMoiety><activeMoiety><code code="{moiety[0]}"/><name>{moiety[1]}</name>'
        "</activeMoiety></activeMoiety>"
        if moiety
        else ""
    )
    return (
        f'<ingredient classCode="ACTIB"><ingredientSubstance><code code="{unii}"/>'
        f"<name>{name}</name>{inner}</ingredientSubstance></ingredient>"
    )


TESTAMOL = ingredient("SALT000001", "TESTAMOL HYDROCHLORIDE", ("BASE000001", "TESTAMOL"))


def make_label(
    sections: str = INDICATIONS,
    *,
    set_id: UUID = SET_ID,
    version: int = 1,
    kind: str = "34391-3",
    ingredients: str = TESTAMOL,
    form: str = "TABLET",
    name: str = "Testamol",
    approval: str = "C73594",
) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<document xmlns="urn:hl7-org:v3">
  <id root="22222222-2222-4222-8222-222222222222"/>
  <code code="{kind}"/>
  <effectiveTime value="20260131"/>
  <setId root="{set_id}"/>
  <versionNumber value="{version}"/>
  <author><assignedEntity><representedOrganization><name>Test Pharma</name>
  </representedOrganization></assignedEntity></author>
  <component><structuredBody>
    <component><section>
      <code code="48780-1"/>
      <subject><manufacturedProduct><manufacturedProduct>
        <name>{name}</name>
        <formCode displayName="{form}"/>
        {ingredients}
        </manufacturedProduct>
        <subjectOf><approval><code code="{approval}"/></approval></subjectOf>
        <consumedIn><substanceAdministration><routeCode displayName="ORAL"/>
        </substanceAdministration></consumedIn>
      </manufacturedProduct></subject>
    </section></component>
    {sections}
  </structuredBody></component>
</document>""".encode()


def section(code: str, title: str, text: str, children: str = "") -> str:
    return (
        f'<component><section><code code="{code}"/><title>{title}</title>'
        f"<text>{text}</text>{children}</section></component>"
    )
