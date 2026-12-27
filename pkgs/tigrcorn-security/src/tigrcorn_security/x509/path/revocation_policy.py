from __future__ import annotations

from .imports import *
from .models import *
from .time import *
from .constraints import *
from .loading import *
from .hostname import *
from .chain import *
from .revocation_material import *
from .revocation_fetch import *

def _explicit_revocation_modes(
    policy: CertificateValidationPolicy,
) -> dict[str, RevocationMode] | None:
    if policy.ocsp_mode is None and policy.crl_mode is None:
        return None
    return {
        'ocsp': policy.ocsp_mode or RevocationMode.OFF,
        'crl': policy.crl_mode or RevocationMode.OFF,
    }


def _enforce_revocation_policy(
    chain: Sequence[x509.Certificate],
    trust_roots: Sequence[x509.Certificate],
    *,
    policy: CertificateValidationPolicy,
    moment: datetime,
) -> None:
    explicit_modes = _explicit_revocation_modes(policy)
    if explicit_modes is None:
        if policy.revocation_mode is RevocationMode.OFF:
            return
        enabled_sources = {'ocsp', 'crl'}
        required_sources: set[str] = set()
    else:
        enabled_sources = {
            source for source, mode in explicit_modes.items()
            if mode is not RevocationMode.OFF
        }
        required_sources = {
            source for source, mode in explicit_modes.items()
            if mode is RevocationMode.REQUIRE
        }
    if not enabled_sources:
        return
    crls, responses = _load_revocation_material(policy.revocation_material)
    fetch_policy = policy.revocation_fetch_policy
    freshness = fetch_policy.freshness if fetch_policy is not None else RevocationFreshnessPolicy()
    revocation_required = (
        policy.revocation_mode is RevocationMode.REQUIRE
        if explicit_modes is None
        else bool(required_sources)
    )
    if (
        not crls
        and not responses
        and fetch_policy is None
        and revocation_required
    ):
        raise ProtocolError('revocation checking was required but no revocation evidence or fetch policy was provided')

    for index in range(len(chain) - 1):
        certificate = chain[index]
        issuer = chain[index + 1]
        statuses = {'ocsp': 'unknown', 'crl': 'unknown'}
        if 'ocsp' in enabled_sources:
            statuses['ocsp'] = _ocsp_status(
                certificate,
                issuer,
                responses=responses,
                trust_roots=trust_roots,
                moment=moment,
                freshness=freshness,
            )
        if 'crl' in enabled_sources:
            statuses['crl'] = _crl_status(
                certificate,
                issuer,
                crls=crls,
                moment=moment,
                freshness=freshness,
            )
        if any(statuses[source] == 'revoked' for source in enabled_sources):
            raise ProtocolError('peer certificate has been revoked')

        online_errors: tuple[str, ...] = ()
        needs_online_evidence = (
            all(statuses[source] != 'good' for source in enabled_sources)
            if explicit_modes is None
            else any(statuses[source] == 'unknown' for source in enabled_sources)
        )
        if fetch_policy is not None and needs_online_evidence:
            fetched = _fetch_online_revocation_material(
                certificate,
                issuer,
                fetch_policy=fetch_policy,
                moment=moment,
            )
            online_errors = fetched.errors
            fetched_statuses = {'ocsp': 'unknown', 'crl': 'unknown'}
            if 'ocsp' in enabled_sources and fetched.ocsp_responses:
                fetched_statuses['ocsp'] = _ocsp_status(
                    certificate,
                    issuer,
                    responses=fetched.ocsp_responses,
                    trust_roots=trust_roots,
                    moment=moment,
                    freshness=freshness,
                )
            if 'crl' in enabled_sources and fetched.crls:
                fetched_statuses['crl'] = _crl_status(
                    certificate,
                    issuer,
                    crls=fetched.crls,
                    moment=moment,
                    freshness=freshness,
                )
            if any(fetched_statuses[source] == 'revoked' for source in enabled_sources):
                raise ProtocolError('peer certificate has been revoked')
            for source in enabled_sources:
                if statuses[source] == 'unknown':
                    statuses[source] = fetched_statuses[source]

        if explicit_modes is None and any(statuses[source] == 'good' for source in enabled_sources):
            continue
        missing_required = [
            source for source in ('ocsp', 'crl')
            if source in required_sources and statuses[source] != 'good'
        ]
        if missing_required or (explicit_modes is None and policy.revocation_mode is RevocationMode.REQUIRE):
            detail = ''
            if online_errors:
                relevant_errors = tuple(
                    error for error in online_errors
                    if not missing_required
                    or any(error.startswith(f'{source.upper()} ') for source in missing_required)
                )
                detail = f': {(relevant_errors or online_errors)[0]}'
            if missing_required:
                source_names = ' and '.join(source.upper() for source in missing_required)
                source_label = 'sources' if len(missing_required) > 1 else 'source'
                raise ProtocolError(
                    f'revocation status could not be established for the required {source_names} {source_label}{detail}'
                )
            raise ProtocolError(f'revocation status could not be established for the certificate chain{detail}')


def verify_certificate_chain(
    chain_pems: Iterable[bytes],
    trust_roots_pems: Iterable[bytes],
    *,
    server_name: str = '',
    moment: datetime | None = None,
    policy: CertificateValidationPolicy | None = None,
) -> x509.Certificate:
    chain = load_pem_certificates(chain_pems)
    if not chain:
        raise ProtocolError('peer did not provide a certificate chain')
    trust_roots = load_pem_certificates(trust_roots_pems)
    if not trust_roots:
        raise ProtocolError('certificate verification requires at least one trusted root or pinned certificate')
    validation_policy = policy or CertificateValidationPolicy()
    if validation_policy.purpose is CertificatePurpose.SERVER_AUTH:
        _validate_server_name(server_name)
    validation_time = _as_utc(moment)

    try:
        if validation_policy.purpose is CertificatePurpose.CLIENT_AUTH:
            verified_chain = _verify_client_path(chain, trust_roots, moment=validation_time, policy=validation_policy)
        else:
            verified_chain = _verify_server_path(
                chain,
                trust_roots,
                server_name=server_name,
                moment=validation_time,
                policy=validation_policy,
            )
    except Exception as exc:
        if _HAS_X509_VERIFICATION and isinstance(exc, verification.VerificationError):
            raise ProtocolError(f'peer certificate chain verification failed: {exc}') from exc
        if isinstance(exc, ProtocolError):
            raise
        raise ProtocolError(f'peer certificate chain verification failed: {exc}') from exc
    except ValueError as exc:
        raise ProtocolError(f'peer certificate chain verification failed: {exc}') from exc

    _enforce_revocation_policy(verified_chain, trust_roots, policy=validation_policy, moment=validation_time)
    return verified_chain[0]

__all__ = [name for name in globals() if not name.startswith('__')]
