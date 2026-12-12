"""Découpage d'une adresse saisie d'un bloc (« 12 rue des Lilas 69290 Craponne ») en rue, code postal et ville."""
import re



def decouper_adresse(texte):
    """Renvoie (rue, code_postal, ville). Sans code postal à 5 chiffres reconnu, tout reste dans la rue."""
    texte = " ".join((texte or "").replace(",", ", ").split()).strip(" ,")
    if not texte:
        return "", "", ""
    # dernier code postal à 5 chiffres (« 12 rue X 69290 Craponne », « 12 rue X, 69290 CRAPONNE », « …\n69290 Craponne »)
    trouves = list(re.finditer(r"\b\d{5}\b", texte))
    if not trouves:
        return texte, "", ""
    m = trouves[-1]
    rue = texte[:m.start()].strip(" ,")
    ville = texte[m.end():].strip(" ,")
    if not rue and not ville:
        return texte, "", ""
    return rue, m.group(0), ville


def joindre_adresse(rue, code_postal, ville):
    """« rue\\nCP ville » (ce que montrent l'acte de caution et les courriers)."""
    bas = " ".join(x for x in (code_postal, ville) if x)
    return "\n".join(x for x in (rue, bas) if x)
