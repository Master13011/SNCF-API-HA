
/* SNCF Train Card — modernisation graphique, compatible avec SNCF-API-HA.
 * Carte autonome, sans dépendance, utilisant les capteurs et device_id existants.
 */

globalThis.customCards ||= [];

if (!globalThis.customCards.some(c => c.type === 'sncf-train-card')) {
  globalThis.customCards.push({
    type: 'sncf-train-card',
    name: 'SNCF Train Card',
    description: 'Horaires SNCF avec rails modernisés',
    preview: true,
    configurable: true
  });
}

class SncfTrainCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });

    this._timer = null;
    this._registry = null;
    this._registryPromise = null;
    this._renderId = 0;
    this._activeDirection = 0;
    this._expanded = {};
    this._openSections = {};
    this._showIntermediateStops = {};
    this._signature = '';
    this._painted = false;
  }

  setConfig(config) {
    if (
      !config.device_id ||
      (Array.isArray(config.device_id) && !config.device_id.length)
    ) {
      throw Error('device_id obligatoire');
    }

    const ids = (
      Array.isArray(config.device_id)
        ? config.device_id
        : [config.device_id]
    ).filter(Boolean);

    this.config = {
      title: 'Trains SNCF',
      train_lines: 10,
      visible_trains: 3,
      direction_titles: '',
      animation_duration: 10,
      update_interval: 30,

      train_emoji: 'mdi:train',
      train_emoji_axial_symmetry: false,

      show_track: true,
      show_duration: true,
      show_status: true,
      show_countdown: true,
      show_platform: true,
      show_arrival_platform: true,
      show_train_units: true,
      show_train_type: true,
      show_onboard_services: true,
      show_train_information: true,

      ...config,
      device_id: ids
    };

    // Compatibilité avec les anciennes configurations en millisecondes.
    if (Number(this.config.update_interval) >= 5000) {
      this.config.update_interval =
        Number(this.config.update_interval) / 1000;
    }

    // Limitation effective à 10 trains.
    this.config.train_lines = Math.max(
      1,
      Math.min(10, Math.floor(Number(this.config.train_lines) || 10))
    );

    // Durée d'apparition anticipée du train : 0 à 100 minutes.
    this.config.animation_duration = Math.max(
      0,
      Math.min(100, Number(this.config.animation_duration) || 0)
    );

    this.config.visible_trains = Math.max(
      1,
      Math.min(10, Math.floor(Number(this.config.visible_trains) || 3))
    );

    this._registry = null;
    this._painted = false;
    this._signature = '';
    this._renderId++;

    this._startTimer();
    this.render();
  }

  static getConfigForm() {
    const bool = n => ({
      name: n,
      default: true,
      selector: { boolean: {} }
    });

    return {
      schema: [
        {
          name: 'device_id',
          required: true,
          selector: {
            device: {
              multiple: true,
              filter: { integration: 'sncf_trains' }
            }
          }
        },
        { name: 'title', selector: { text: {} } },
        {
          name: 'visible_trains',
          selector: { number: { min: 1, max: 10, step: 1 } }
        },
        { name: 'direction_titles', selector: { text: {} } },
        {
          name: 'train_lines',
          selector: { number: { min: 1, max: 10, step: 1 } }
        },
        {
          name: 'animation_duration',
          selector: { number: { min: 0, max: 100, step: 1 } }
        },
        {
          name: 'update_interval',
          selector: { number: { min: 5, max: 3600, step: 1 } }
        },

        bool('show_countdown'),
        bool('show_track'),
        bool('show_duration'),
        bool('show_status'),
        bool('show_platform'),
        bool('show_arrival_platform'),
        bool('show_train_units'),
        bool('show_train_type'),
        bool('show_onboard_services'),
        bool('show_train_information'),

        { name: 'train_emoji', selector: { icon: {} } },
        bool('train_emoji_axial_symmetry')
      ],

      computeLabel: s => ({
        device_id: 'Appareils SNCF',
        title: 'Titre',
        visible_trains: 'Trains affichés avant Voir plus',
        direction_titles: 'Titres des directions (séparés par |)',
        train_lines: 'Nombre de trains (maximum 10)',
        animation_duration: 'Afficher le train avant départ (minutes)',
        update_interval: 'Actualisation (secondes)',

        show_countdown: 'Compte à rebours avant le départ',
        show_track: 'Afficher le rail',
        show_duration: 'Afficher la durée',
        show_status: 'Afficher le statut',
        show_platform: 'Afficher la voie de départ',
        show_arrival_platform: 'Afficher la voie d’arrivée',
        show_train_units: 'Afficher le nombre de rames',
        show_train_type: 'Afficher le matériel roulant',
        show_onboard_services: 'Afficher les services à bord',
        show_train_information: 'Afficher les informations du train',

        train_emoji: 'Icône du train',
        train_emoji_axial_symmetry: 'Inverser horizontalement le train'
      })[s.name]
    };
  }

  static getStubConfig() {
    return {
      device_id: [],
      title: 'Trains SNCF',
      train_lines: 10,
      visible_trains: 3,
      animation_duration: 10,
      show_track: true,
      show_duration: true,
      show_status: true,
      show_countdown: true,
      show_platform: true,
      show_arrival_platform: true,
      show_train_units: true,
      show_train_type: true,
      show_onboard_services: true,
      show_train_information: true
    };
  }

  set hass(value) {
    this._hass = value;

    this.style.setProperty(
      '--sncf-warning-color',
      value.themes?.darkMode === true
        ? 'var(--warning-color,#f59e0b)'
        : '#a65b00'
    );

    this.render();
  }

  connectedCallback() {
    this._startTimer();
  }

  disconnectedCallback() {
    this._stopTimer();
    this._renderId++;
  }

  getCardSize() {
    return Math.max(
      2,
      Math.ceil(((this.config?.train_lines || 3) + 1) / 2)
    );
  }

  _stopTimer() {
    if (this._timer) {
      clearInterval(this._timer);
      this._timer = null;
    }
  }

  _startTimer() {
    this._stopTimer();

    if (!this.isConnected || !this.config) return;

    this._timer = setInterval(
      () => this.render(),
      Math.max(5, Number(this.config.update_interval) || 30) * 1000
    );
  }

  async _entities() {
    if (!this._registry) {
      if (!this._registryPromise) {
        this._registryPromise = this._hass
          .callWS({ type: 'config/entity_registry/list' })
          .then(data => {
            this._registry = data;
            return data;
          })
          .finally(() => {
            this._registryPromise = null;
          });
      }

      await this._registryPromise;
    }

    const now = Date.now();
    const limit = Math.max(
      1,
      Math.min(10, Number(this.config.train_lines) || 10)
    );

    return this.config.device_id.map(deviceId => {
      const trains = this._registry
        .filter(
          e =>
            e.device_id === deviceId &&
            e.entity_id.startsWith('sensor.') &&
            e.entity_id.includes('train')
        )
        .map(e => this._hass.states[e.entity_id])
        .filter(
          e =>
            e?.attributes?.departure_time &&
            e.attributes.arrival_time
        )
        .filter(e => {
          const t = this._date(e.attributes.arrival_time);
          return Number.isFinite(t) && t + 30 * 60000 >= now;
        })
        .sort(
          (a, b) =>
            this._date(a.attributes.departure_time) -
            this._date(b.attributes.departure_time)
        )
        .slice(0, limit);

      return { deviceId, trains };
    });
  }

  _date(value) {
    if (!value) return NaN;

    const m = String(value).match(
      /^(\d{2})\/(\d{2})\/(\d{4})\s*-\s*(\d{2}):(\d{2})$/
    );

    if (m) {
      return new Date(
        +m[3],
        +m[2] - 1,
        +m[1],
        +m[4],
        +m[5]
      ).getTime();
    }

    return new Date(value).getTime();
  }

  _time(v) {
    const d = this._date(v);

    return Number.isFinite(d)
      ? new Date(d).toLocaleTimeString('fr-FR', {
          hour: '2-digit',
          minute: '2-digit'
        })
      : '--:--';
  }

  _escape(v) {
    return String(v === undefined || v === null ? '' : v)
      .replace(/[&<>"']/g, c => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
      })[c]);
  }

  // Gestion de l'icône et de son inversion horizontale.
  _icon(value, fallback) {
    const v = String(value || fallback || '');

    const flipped = this.config.train_emoji_axial_symmetry
      ? ' flipped'
      : '';

    const content = /^[a-z][a-z0-9-]*:[a-z0-9-]+$/i.test(v)
      ? `<ha-icon icon="${this._escape(v)}"></ha-icon>`
      : `<span class="emoji">${this._escape(v)}</span>`;

    return `<span class="train-icon${flipped}">${content}</span>`;
  }

  _line(entity) {
    const a = entity.attributes;
    const now = Date.now();

    const dep = this._date(a.departure_time);
    const arr = this._date(a.arrival_time);

    const baseDep = this._time(
      a.base_departure_time || a.departure_time
    );

    const baseArr = this._time(
      a.base_arrival_time || a.arrival_time
    );

    const realDep = this._time(a.departure_time);
    const realArr = this._time(a.arrival_time);

    const delay = Math.max(0, Number(a.delay_minutes) || 0);
    const journeyStatus = String(a.journey_status || '').toUpperCase();
    const cancelled =
      ['NO_SERVICE', 'CANCELLED', 'CANCELED'].includes(journeyStatus) ||
      String(a.disruption_effect || '').toUpperCase() === 'NO_SERVICE';

    const running = !cancelled && now >= dep && now < arr;
    const arrived = !cancelled && now >= arr;

    // Un train supprimé ou déjà arrivé ne doit pas être présenté comme retardé.
    const late = !cancelled && !arrived && (delay > 0 || !!a.has_delay);

    const state = cancelled
      ? 'cancelled'
      : arrived
        ? 'arrived'
        : late
          ? delay > 15 ? 'late severe' : 'late moderate'
          : running
            ? 'running'
            : 'ontime';

    const label = cancelled
      ? 'SUPPRIMÉ'
      : arrived
        ? 'Arrivé'
        : late
          ? delay > 0 ? `+${delay} min` : 'Retard'
          : running
            ? 'En circulation'
            : 'À l’heure';

    const duration = Number(a.duration_minutes);

    const progress =
      arr > dep
        ? Math.max(0, Math.min(100, ((now - dep) / (arr - dep)) * 100))
        : 0;

    // Apparition du train avant le départ selon animation_duration.
    // Exemple : 10 = apparition 10 minutes avant le départ.
    const animationWindow =
      Math.max(0, Number(this.config.animation_duration) || 0) * 60000;

    const showTrain =
      Number.isFinite(dep) &&
      Number.isFinite(arr) &&
      !cancelled &&
      now >= dep - animationWindow &&
      now < arr;

    const time = (base, real) =>
      late && base !== real
        ? `<span class="original">${this._escape(base)}</span>
           <span class="actual">${this._escape(real)}</span>`
        : `<span class="actual">${this._escape(real)}</span>`;

    const durationLabel =
      Number.isFinite(duration) && duration > 0
        ? `${Math.round(duration)} min`
        : '';

    const platform = String(a.platform || '').trim();

    const showPlatform =
      this.config.show_platform &&
      platform &&
      !['N/A', 'UNKNOWN', 'UNAVAILABLE', 'NONE'].includes(
        platform.toUpperCase()
      );

    const arrivalPlatform = String(a.arrival_platform || '').trim();

    const showArrivalPlatform =
      this.config.show_arrival_platform &&
      arrivalPlatform &&
      !['N/A', 'UNKNOWN', 'UNAVAILABLE', 'NONE'].includes(
        arrivalPlatform.toUpperCase()
      );

    const arrivalInfo = showArrivalPlatform
      ? `<div class="platform-line arrival-platform">
           <span class="platform-label">Voie</span>
           <strong>${this._escape(arrivalPlatform)}</strong>
         </div>`
      : '';

    const units = Number(a.train_units);

    const showUnits =
      this.config.show_train_units &&
      Number.isInteger(units) &&
      units > 0;

    const rawTrainType = String(a.train_type || '').trim();

    const knownType =
      rawTrainType &&
      !['N/A', 'UNKNOWN', 'UNAVAILABLE', 'NONE', 'NULL'].includes(
        rawTrainType.toUpperCase()
      );

    const hauled = a.train_family === 'Matériel tracté';

    const trainType = hauled
      ? `Train tracté${
          knownType
            ? ' · ' + rawTrainType.replace(/^Locomotive\s+/i, '')
            : ''
        }`
      : knownType
        ? rawTrainType
        : '';

    const showType = this.config.show_train_type && !!trainType;

    const departureInfo = showPlatform
      ? `<div class="platform-line departure-platform">
           <span class="platform-label">Voie</span>
           <strong>${this._escape(platform)}</strong>
         </div>`
      : '';

    const trainInfo = [
      showUnits
        ? `<span class="train-detail">
             <ha-icon icon="mdi:train-variant"></ha-icon>
             ${units} ${units === 1 ? 'rame' : 'rames'}
           </span>`
        : '',

      showType
        ? `<span class="train-detail train-type">
             ${this._escape(trainType)}
           </span>`
        : ''
    ].filter(Boolean).join('');

    const countdown =
      this.config.show_countdown && !cancelled && now < dep
        ? `<span class="countdown" data-departure="${dep}">
             ${this._countdown(dep, now)}
           </span>`
        : '';

    const disruptionCause = String(a.disruption_cause || '').trim();
    const disruptionMessage = String(a.disruption_message || '').trim();

    const disruptionInfo = disruptionCause
      ? `<div class="disruption-reason">
           <ha-icon icon="mdi:alert-circle-outline"></ha-icon>
           <span>${this._escape(disruptionCause)}</span>
         </div>`
      : disruptionMessage
        ? `<div class="disruption-reason">
             <ha-icon icon="mdi:alert-circle-outline"></ha-icon>
             <span>${this._escape(disruptionMessage)}</span>
           </div>`
        : '';

    const disruptionDetails =
      disruptionMessage &&
      disruptionCause &&
      disruptionMessage.toLocaleLowerCase() !==
        disruptionCause.toLocaleLowerCase()
        ? `<details class="disruption-details">
             <summary>Informations complémentaires</summary>
             <p>${this._escape(disruptionMessage)}</p>
           </details>`
        : '';

    // Services G&C : afficher le pictogramme distant uniquement pour les URL HTTPS.
    const services = Array.isArray(a.onboard_services)
      ? a.onboard_services.filter(
          service => service && typeof service === 'object' && service.libelle
        )
      : [];

    const onboardServices = this.config.show_onboard_services && services.length
      ? `<details class="onboard-services collapsible" data-section="services:${this._escape(entity.entity_id)}" ${this._openSections[`services:${entity.entity_id}`] ? 'open' : ''}>
           <summary class="extra-heading">
             <ha-icon icon="mdi:train-car"></ha-icon>
             <span>Services à bord (${services.length})</span>
             <ha-icon class="collapse-chevron" icon="mdi:chevron-down"></ha-icon>
           </summary>
           <div class="collapsible-content">
             <div class="service-list">
               ${services.map(service => {
                 const label = this._escape(service.libelle);
                 const url = String(service.url || '').replace(/\\/g, '');
                 const safeUrl = url.toLowerCase().startsWith('https://') ? this._escape(url) : '';
                 return `<span class="service-item">
                   ${safeUrl
                     ? `<img src="${safeUrl}" alt="" loading="lazy" referrerpolicy="no-referrer">`
                     : '<ha-icon icon="mdi:check-circle-outline"></ha-icon>'}
                   <span>${label}</span>
                 </span>`;
               }).join('')}
             </div>
           </div>
         </details>`
      : '';

    // Informations de circulation distinctes des perturbations Navitia déjà affichées.
    const trainMessages = Array.isArray(a.train_information)
      ? a.train_information.filter(
          message => message && typeof message === 'object' && message.value
        )
      : [];

    const trainInformation = this.config.show_train_information && trainMessages.length
      ? `<section class="train-information" aria-label="Informations du train">
           <div class="extra-heading">
             <ha-icon icon="mdi:information-outline"></ha-icon>
             <span>Informations du train</span>
           </div>
           ${trainMessages.map(message => {
             const category = String(message.category || message.LibelTypeMessage || '').trim();
             return `<div class="train-message">
               ${category ? `<span class="message-category">${this._escape(category)}</span>` : ''}
               <span>${this._escape(message.value)}</span>
             </div>`;
           }).join('')}
         </section>`
      : '';

    const intermediateStops = Array.isArray(a.intermediate_stops)
      ? a.intermediate_stops.filter(stop => stop && typeof stop === 'object')
      : [];
    const stopsBeforeDeparture = intermediateStops.filter(stop => stop.before_departure === true);
    const stopsAfterDeparture = intermediateStops.filter(stop => stop.before_departure !== true);
    const stopsVisible = !!this._showIntermediateStops[entity.entity_id];
    const renderStops = stops => stops.map(stop => {
      const name = this._escape(stop.name || stop.uic || 'Arrêt');
      const arrival = stop.scheduled_arrival || stop.scheduled_time || '';
      const departure = stop.scheduled_departure || '';
      const actual = stop.actual_arrival || stop.actual_time || '';
      const times = [arrival && this._time(arrival), departure && this._time(departure)].filter(Boolean);
      const platform = stop.platform ? ` · Voie ${this._escape(stop.platform)}` : '';
      return `<li><span class="stop-name">${name}</span><span class="stop-meta">${times.map(t => this._escape(t)).join(' / ')}${platform}</span>${actual && actual !== arrival ? `<span class="stop-actual">Réel : ${this._escape(this._time(actual))}</span>` : ''}</li>`;
    }).join('');
    const intermediateStopsSection = intermediateStops.length
      ? `<div class="intermediate-stops-control">
           <button type="button" class="stops-toggle" data-toggle-stops="${this._escape(entity.entity_id)}" aria-expanded="${stopsVisible}">
             <ha-icon icon="mdi:map-marker-path"></ha-icon>
             <span>${stopsVisible ? 'Masquer' : 'Afficher'} les arrêts intermédiaires (${intermediateStops.length})</span>
           </button>
         </div>
         <div class="intermediate-stops-content" ${stopsVisible ? '' : 'hidden'}>
           <details class="intermediate-stops collapsible" data-section="stops:${this._escape(entity.entity_id)}" ${this._openSections[`stops:${entity.entity_id}`] ? 'open' : ''}>
             <summary class="extra-heading">
               <span>Arrêts intermédiaires</span>
               <ha-icon class="collapse-chevron" icon="mdi:chevron-down"></ha-icon>
             </summary>
             ${stopsBeforeDeparture.length ? `<section class="stop-group"><h4>Avant votre gare de départ</h4><ol class="stop-list">${renderStops(stopsBeforeDeparture)}</ol></section>` : ''}
             ${stopsAfterDeparture.length ? `<section class="stop-group"><h4>Après votre gare de départ</h4><ol class="stop-list">${renderStops(stopsAfterDeparture)}</ol></section>` : ''}
           </details>
         </div>`
      : '';

    return `
      <article class="train-row ${state}">
        <div class="journey">

          <div class="station depart">
            <span class="station-caption">Départ</span>
            <div class="times">${time(baseDep, realDep)}</div>
            ${departureInfo}
          </div>

          <div class="middle">
            ${
              this.config.show_track
                ? `<div class="track">
                     <div class="track-fill"
                       style="width:${running || arrived ? progress : 0}%">
                     </div>
                     ${
                       showTrain
                         ? `<span class="moving-train"
                              style="left:${progress}%">
                              ${this._icon(this.config.train_emoji, 'mdi:train')}
                            </span>`
                         : ''
                     }
                   </div>`
                : '<ha-icon icon="mdi:arrow-right"></ha-icon>'
            }
          </div>

          <div class="station arrive">
            <span class="station-caption">Arrivée</span>
            <div class="times">${time(baseArr, realArr)}</div>
            ${arrivalInfo}
          </div>

        </div>

        <div class="train-footer">
          <div class="train-meta">
            <span class="ter-pill">TER</span>

            ${trainInfo
              ? `<span class="train-details">${trainInfo}</span>`
              : ''}

            ${
              this.config.show_duration && durationLabel
                ? `<span class="duration">
                     <ha-icon icon="mdi:clock-outline"></ha-icon>
                     ${durationLabel}
                   </span>`
                : ''
            }

            ${countdown}
          </div>

          ${
            this.config.show_status
              ? `<span class="status">
                   <span class="dot"></span>${label}
                 </span>`
              : ''
          }
        </div>

        ${disruptionInfo}
        ${disruptionDetails}
        ${trainInformation}
        ${onboardServices}
        ${intermediateStopsSection}

      </article>
    `;
  }

  _countdown(dep, now = Date.now()) {
    const diff = dep - now;

    if (!Number.isFinite(diff) || diff <= 0) return '';

    const minutes = Math.ceil(diff / 60000);

    if (minutes >= 1440) {
      return `Dans ${Math.floor(minutes / 1440)} j`;
    }

    if (minutes >= 60) {
      return `Dans ${Math.floor(minutes / 60)} h ${String(
        minutes % 60
      ).padStart(2, '0')}`;
    }

    return `Dans ${minutes} min`;
  }

  _updateLive(groups) {
    const now = Date.now();

    this.shadowRoot.querySelectorAll('[data-departure]').forEach(el => {
      const dep = Number(el.dataset.departure);

      el.textContent = this._countdown(dep, now);
      el.hidden = now >= dep;
    });
  }

  _directionName(group, index) {
    const configured = String(this.config.direction_titles || '')
      .split('|')
      .map(s => s.trim());

    if (configured[index]) return configured[index];

    const a = group.trains[0]?.attributes;

    return a?.route_name || a?.direction || `Trajet ${index + 1}`;
  }

  _view(groups) {
    if (!groups.length) {
      return '<p class="empty">Aucun trajet configuré.</p>';
    }

    const index = Math.max(
      0,
      Math.min(this._activeDirection, groups.length - 1)
    );

    const group = groups[index];
    const count = group.trains.length;

    const visible = Math.max(
      1,
      Number(this.config.visible_trains) || 3
    );

    const expanded = !!this._expanded[group.deviceId];

    const shown = expanded
      ? group.trains
      : group.trains.slice(0, visible);

    const name = this._escape(this._directionName(group, index));

    return `
      <nav aria-label="Choix du sens">

        <button type="button" class="arrow-btn"
          data-prev aria-label="Sens précédent">
          <ha-icon icon="mdi:chevron-left"></ha-icon>
        </button>

        <div class="direction-label">
          <span>${name}</span>
          <small>${index + 1} / ${groups.length} · ${count} trains</small>
        </div>

        <button type="button" class="arrow-btn"
          data-next aria-label="Sens suivant">
          <ha-icon icon="mdi:chevron-right"></ha-icon>
        </button>

      </nav>

      <div class="direction-dots" aria-hidden="true">
        ${groups.map((g, i) =>
          `<span class="${i === index ? 'active' : ''}"></span>`
        ).join('')}
      </div>



      <div class="trains">
        ${
          shown.length
            ? shown.map(t => this._line(t)).join('')
            : '<p class="empty">Aucun train disponible pour ce sens.</p>'
        }
      </div>

      ${
        count > visible
          ? `<button type="button" class="more"
               data-more aria-expanded="${expanded}">
               ${expanded ? 'Voir moins' : `Voir plus (${count - visible} trains)`}
               <ha-icon icon="mdi:chevron-${expanded ? 'up' : 'down'}"></ha-icon>
             </button>`
          : ''
      }
    `;
  }

  _attachActions(groups) {
    const panel = this.shadowRoot.querySelector('.panel');

    if (!panel) return;

    panel.querySelector('[data-prev]')?.addEventListener('click', () => {
      this._activeDirection =
        (this._activeDirection + groups.length - 1) % groups.length;

      this._updatePanel(groups);
    });

    panel.querySelector('[data-next]')?.addEventListener('click', () => {
      this._activeDirection =
        (this._activeDirection + 1) % groups.length;

      this._updatePanel(groups);
    });

    panel.querySelectorAll('[data-toggle-stops]').forEach(button => {
      button.addEventListener('click', () => {
        const entityId = button.dataset.toggleStops;
        this._showIntermediateStops[entityId] = !this._showIntermediateStops[entityId];
        this._updatePanel(groups);
      });
    });

    panel.querySelectorAll('details[data-section]').forEach(details => {
      details.addEventListener('toggle', () => {
        this._openSections[details.dataset.section] = details.open;
      });
    });

    panel.querySelector('[data-more]')?.addEventListener('click', () => {
      const id = groups[this._activeDirection].deviceId;

      this._expanded[id] = !this._expanded[id];

      this._updatePanel(groups);
    });
  }

  _updatePanel(groups) {
    const panel = this.shadowRoot.querySelector('.panel');

    if (!panel) return;

    panel.innerHTML = this._view(groups);

    this._attachActions(groups);
    this._updateLive(groups);
  }

  async render() {
    if (!this.config || !this._hass || !this.isConnected) return;

    const id = ++this._renderId;

    try {
      const groups = await this._entities();

      if (id !== this._renderId || !this.isConnected) return;

      // Signature complète des attributs utilisés dans l'affichage.
      const signature = JSON.stringify(
        groups.map(g => [
          g.deviceId,
          g.trains.map(t => [
            t.entity_id,
            t.attributes.departure_time,
            t.attributes.arrival_time,
            t.attributes.base_departure_time,
            t.attributes.base_arrival_time,
            t.attributes.delay_minutes,
            t.attributes.has_delay,
            t.attributes.journey_status,
            t.attributes.disruption_effect,
            t.attributes.disruption_cause,
            t.attributes.disruption_message,
            t.attributes.platform,
            t.attributes.arrival_platform,
            t.attributes.train_units,
            t.attributes.train_type,
            t.attributes.train_family,
            t.attributes.onboard_services,
            t.attributes.train_information,
            t.attributes.intermediate_stops,
            t.attributes.train_brand,
            t.attributes.duration_minutes,
            t.attributes.route_name,
            t.attributes.direction
          ])
        ])
      );

      // Évite de reconstruire le DOM inutilement.
      if (this._painted && signature === this._signature) {
        this._updateLive(groups);
        return;
      }

      this._signature = signature;

      if (!this._painted) {
        this.shadowRoot.innerHTML = `
          <style>${this._css()}</style>
          <ha-card>
            <header>
              <ha-icon icon="mdi:train"></ha-icon>
              <span>${this._escape(this.config.title)}</span>
            </header>
            <div class="panel"></div>
          </ha-card>
        `;

        this._painted = true;
      }

      this._updatePanel(groups);

    } catch (e) {
      if (id !== this._renderId) return;

      if (!this._painted) {
        this.shadowRoot.innerHTML = `
          <ha-card>
            <div style="padding:16px">
              Impossible de charger les trains :
              ${this._escape(e.message)}
            </div>
          </ha-card>
        `;
      }
    }
  }

  _css() {
    return `
      :host {
        display: block;
        min-width: 0;
        max-width: 100%;
        overflow-anchor: none;
        --accent: var(--primary-color,#4c91ff);
      }

      * {
        box-sizing: border-box;
      }

      ha-card {
        width: 100%;
        max-width: 100%;
        min-width: 0;
        background: var(--ha-card-background,var(--card-background-color));
        color: var(--primary-text-color);
        border-radius: 20px;
        overflow: hidden;
        border: 1px solid var(--divider-color);
        box-shadow: 0 8px 24px rgba(0,0,0,.08);
      }

      header {
        display: flex;
        align-items: center;
        gap: 10px;
        padding: 17px 16px 12px;
        font-weight: 750;
        font-size: 1.1rem;
      }

      header ha-icon {
        color: var(--accent);
      }

      .panel,
      .trains {
        overflow-anchor: none;
        min-width: 0;
        max-width: 100%;
      }

      .train-details {
        display: inline-flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 4px 10px;
        font-size: .72rem;
        color: var(--secondary-text-color);
        min-width: 0;
      }

      .platform-line {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        margin-top: 7px;
        font-size: .79rem;
        font-weight: 700;
        white-space: nowrap;
        color: var(--primary-text-color);
      }

      .platform-line strong {
        font-size: 1.12rem;
        font-weight: 850;
        color: var(--primary-color,#03a9f4);
      }

      .arrival-platform {
        align-self: flex-end;
        justify-content: flex-end;
      }

      .train-detail {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        min-width: 0;
      }

      .train-detail ha-icon {
        --mdc-icon-size: 15px;
        flex-shrink: 0;
      }

      .train-type {
        overflow-wrap: anywhere;
      }

      nav {
        display: flex;
        align-items: center;
        gap: 7px;
        margin: 2px 12px 0;
        padding: 8px 5px;
        border-radius: 15px;
        background: var(--secondary-background-color,rgba(100,120,160,.09));
        border: 1px solid var(--divider-color);
      }

      .arrow-btn {
        display: grid;
        place-items: center;
        flex: 0 0 36px;
        width: 36px;
        height: 38px;
        border: 0;
        border-radius: 11px;
        background: var(--card-background-color,rgba(100,120,160,.15));
        color: var(--accent);
        cursor: pointer;
        touch-action: manipulation;
        -webkit-tap-highlight-color: transparent;
      }

      .direction-label {
        flex: 1;
        min-width: 0;
        text-align: center;
        line-height: 1.3;
      }

      .direction-label span {
        display: block;
        font-size: .92rem;
        font-weight: 750;
        overflow-wrap: anywhere;
      }

      .direction-label small {
        display: block;
        color: var(--secondary-text-color);
        font-size: .7rem;
        margin-top: 4px;
      }

      .direction-dots {
        display: flex;
        justify-content: center;
        gap: 6px;
        padding: 10px 0 5px;
      }

      .direction-dots span {
        width: 5px;
        height: 5px;
        border-radius: 9px;
        background: var(--divider-color);
      }

      .direction-dots span.active {
        width: 19px;
        background: var(--accent);
      }

      .trains {
        padding: 2px 12px 0;
      }

      .train-row {
        min-width: 0;
        max-width: 100%;
        overflow: hidden;
        padding: 13px 12px 11px;
        margin: 9px 0;
        border-radius: 15px;
        border: 1px solid var(--divider-color);
        background: var(--secondary-background-color,rgba(100,120,160,.07));
      }

      .journey {
        display: grid;
        grid-template-columns: minmax(0,auto) minmax(16px,1fr) minmax(0,auto);
        align-items: center;
        gap: 8px;
        min-width: 0;
        width: 100%;
      }

      .station {
        display: flex;
        flex-direction: column;
        gap: 3px;
        min-width: 0;
        max-width: 100%;
      }

      .station.depart {
        overflow: visible;
      }

      .station.arrive {
        text-align: right;
      }

      .station-caption {
        font-size: .59rem;
        text-transform: uppercase;
        letter-spacing: .08em;
        color: var(--secondary-text-color);
        font-weight: 650;
      }

      .times {
        display: flex;
        flex-direction: column;
        gap: 2px;
        line-height: 1.15;
        font-variant-numeric: tabular-nums;
      }

      .actual {
        font-size: clamp(.94rem,4.5vw,1.27rem);
        font-weight: 800;
        letter-spacing: -.035em;
        white-space: nowrap;
      }

      .original {
        font-size: .72rem;
        color: var(--secondary-text-color);
        text-decoration: line-through;
      }

      .middle {
        min-width: 16px;
        display: flex;
        align-items: center;
        justify-content: center;
        position: relative;
      }

      .track {
        height: 4px;
        width: 100%;
        position: relative;
        border-radius: 9px;
        background: var(--divider-color);
      }

      .track::before,
      .track::after {
        content: '';
        position: absolute;
        top: -3px;
        width: 10px;
        height: 10px;
        border-radius: 50%;
        background: var(--secondary-text-color);
        opacity: .55;
      }

      .track::before {
        left: 0;
      }

      .track::after {
        right: 0;
      }

      .track-fill {
        height: 100%;
        background: var(--accent);
        border-radius: 9px;
        transition: width .5s ease;
      }

      .moving-train {
        position: absolute;
        top: -26px;
        transform: translateX(-50%);
        color: var(--accent);
        transition: left .5s ease;
      }

      .moving-train ha-icon {
        --mdc-icon-size: 23px;
      }

      /* Inversion horizontale de l'icône ou de l'emoji. */
      .train-icon {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        transform-origin: center;
      }

      .train-icon.flipped {
        transform: scaleX(-1);
      }

      .train-icon .emoji {
        display: inline-block;
        line-height: 1;
      }

      .train-footer {
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 7px;
        margin-top: 12px;
        min-width: 0;
      }

      .train-meta {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 6px;
        min-width: 0;
        color: var(--secondary-text-color);
        font-size: .72rem;
      }

      .ter-pill {
        padding: 3px 7px;
        border: 1px solid var(--divider-color);
        border-radius: 7px;
        font-size: .66rem;
        font-weight: 750;
      }

      .duration {
        display: inline-flex;
        align-items: center;
        gap: 3px;
        white-space: nowrap;
      }

      .duration ha-icon {
        --mdc-icon-size: 14px;
      }

      .countdown {
        color: var(--accent);
        font-weight: 700;
        white-space: nowrap;
      }

      .countdown[hidden] {
        display: none;
      }

      .status {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 6px 9px;
        border-radius: 9px;
        background: color-mix(in srgb,var(--success-color,#43a047) 12%,transparent);
        color: var(--success-color,#43a047);
        font-size: .72rem;
        font-weight: 750;
        white-space: nowrap;
      }

      .disruption-reason {
        display: flex;
        align-items: flex-start;
        gap: 7px;
        margin-top: 9px;
        padding: 8px 10px;
        border-radius: 10px;
        background: color-mix(in srgb,var(--sncf-warning-color,var(--warning-color,#f59e0b)) 10%,transparent);
        color: var(--primary-text-color);
        font-size: .76rem;
        line-height: 1.4;
        overflow-wrap: anywhere;
      }

      .disruption-reason ha-icon {
        --mdc-icon-size: 16px;
        flex-shrink: 0;
        color: var(--sncf-warning-color,var(--warning-color,#f59e0b));
      }

      .disruption-details {
        margin: 5px 0 0 27px;
        color: var(--secondary-text-color);
        font-size: .72rem;
        line-height: 1.4;
      }

      .disruption-details summary {
        cursor: pointer;
        display: inline-block;
      }

      .disruption-details p {
        margin: 5px 0 0;
        white-space: pre-line;
        overflow-wrap: anywhere;
      }

      .collapsible {
        display: block;
        margin-top: 9px;
        border-top: 1px solid var(--divider-color);
      }

      .collapsible > summary {
        list-style: none;
        display: flex;
        align-items: center;
        gap: 7px;
        margin: 0;
        padding: 9px 2px 7px;
        cursor: pointer;
        text-transform: none;
        letter-spacing: 0;
        color: var(--primary-text-color);
      }

      .collapsible > summary::-webkit-details-marker {
        display: none;
      }

      .collapse-chevron {
        margin-left: auto;
        transition: transform .2s ease;
      }

      .collapsible[open] .collapse-chevron {
        transform: rotate(180deg);
      }

      .collapsible-content {
        padding: 0 0 8px;
      }

      .intermediate-stops-control {
        margin-top: 8px;
      }

      .stops-toggle {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        padding: 6px 10px;
        border: 1px solid var(--divider-color);
        border-radius: 8px;
        background: var(--ha-card-background, var(--card-background-color));
        color: var(--primary-text-color);
        font: inherit;
        font-size: .78rem;
        cursor: pointer;
      }

      .intermediate-stops-content[hidden] {
        display: none;
      }

      .stop-group h4 {
        margin: 8px 0 2px 22px;
        color: var(--secondary-text-color);
        font-size: .72rem;
        font-weight: 600;
      }

      .stop-list {
        list-style: none;
        margin: 0;
        padding: 0 0 5px 22px;
      }

      .stop-list li {
        display: grid;
        grid-template-columns: minmax(0,1fr) auto;
        gap: 2px 8px;
        padding: 6px 0;
        border-bottom: 1px solid var(--divider-color);
        font-size: .75rem;
      }

      .stop-name {
        font-weight: 700;
        overflow-wrap: anywhere;
      }

      .stop-meta,
      .stop-actual {
        color: var(--secondary-text-color);
        font-size: .7rem;
        text-align: right;
      }

      .stop-actual {
        grid-column: 1 / -1;
        text-align: left;
      }

      .onboard-services,
      .train-information {
        margin-top: 9px;
        padding-top: 8px;
        border-top: 1px solid var(--divider-color);
      }

      .extra-heading {
        display: flex;
        align-items: center;
        gap: 6px;
        margin-bottom: 7px;
        color: var(--secondary-text-color);
        font-size: .7rem;
        font-weight: 750;
        text-transform: uppercase;
        letter-spacing: .045em;
      }

      .extra-heading ha-icon {
        --mdc-icon-size: 15px;
        color: var(--accent);
      }

      .service-list {
        display: flex;
        flex-wrap: wrap;
        gap: 7px;
      }

      .service-item {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        max-width: 100%;
        padding: 5px 8px;
        border: 1px solid var(--divider-color);
        border-radius: 9px;
        background: var(--card-background-color);
        color: var(--primary-text-color);
        font-size: .72rem;
        line-height: 1.25;
      }

      .service-item img {
        width: 21px;
        height: 21px;
        object-fit: contain;
        flex: 0 0 21px;
      }

      .service-item ha-icon {
        --mdc-icon-size: 18px;
        color: var(--accent);
        flex: 0 0 18px;
      }

      .train-message {
        display: flex;
        flex-direction: column;
        gap: 3px;
        margin-top: 5px;
        padding: 7px 9px;
        border-radius: 8px;
        background: color-mix(in srgb,var(--sncf-warning-color,var(--warning-color,#f59e0b)) 9%,transparent);
        font-size: .74rem;
        line-height: 1.4;
        overflow-wrap: anywhere;
      }

      .message-category {
        color: var(--sncf-warning-color,var(--warning-color,#f59e0b));
        font-size: .62rem;
        font-weight: 800;
        text-transform: uppercase;
        letter-spacing: .04em;
      }

      .dot {
        height: 7px;
        width: 7px;
        border-radius: 50%;
        background: currentColor;
      }

      .late.moderate .actual,
      .late.moderate .status {
        color: var(--sncf-warning-color,var(--warning-color,#f59e0b));
      }

      .late.severe .actual,
      .late.severe .status {
        color: var(--error-color,#e53935);
      }

      .late.moderate .status {
        background: color-mix(in srgb,var(--sncf-warning-color,var(--warning-color,#f59e0b)) 12%,transparent);
      }

      .late.severe .status {
        background: color-mix(in srgb,var(--error-color,#e53935) 12%,transparent);
      }

      .late.moderate .track-fill {
        background: var(--sncf-warning-color,var(--warning-color,#f59e0b));
      }

      .late.severe .track-fill {
        background: var(--error-color,#e53935);
      }

      .late.moderate .moving-train {
        color: var(--sncf-warning-color,var(--warning-color,#f59e0b));
      }

      .late.severe .moving-train {
        color: var(--error-color,#e53935);
      }

      .running .status {
        color: var(--accent);
        background: color-mix(in srgb,var(--accent) 12%,transparent);
      }

      .arrived .status {
        color: var(--secondary-text-color);
        background: var(--secondary-background-color);
      }

      .cancelled .status {
        color: var(--error-color,#e53935);
        background: color-mix(in srgb,var(--error-color,#e53935) 13%,transparent);
      }

      .cancelled .status .dot {
        background: var(--error-color,#e53935);
      }

      .cancelled .actual {
        color: var(--secondary-text-color);
        text-decoration: line-through;
      }

      .cancellation-note {
        display: flex;
        justify-content: center;
        align-items: center;
        gap: 6px;
        margin: 10px 15px 15px;
        color: var(--secondary-text-color);
        font-size: .7rem;
        text-align: center;
        line-height: 1.35;
      }

      .cancellation-note ha-icon {
        --mdc-icon-size: 15px;
        flex-shrink: 0;
      }

      .more {
        display: flex;
        justify-content: center;
        align-items: center;
        gap: 8px;
        width: calc(100% - 24px);
        margin: 12px;
        padding: 13px;
        border: 1px solid var(--divider-color);
        border-radius: 12px;
        background: var(--secondary-background-color,rgba(100,120,160,.09));
        color: var(--accent);
        font-size: .85rem;
        font-weight: 750;
        cursor: pointer;
        touch-action: manipulation;
        -webkit-tap-highlight-color: transparent;
      }

      .more ha-icon {
        --mdc-icon-size: 19px;
      }

      .empty {
        padding: 20px;
        text-align: center;
        color: var(--secondary-text-color);
      }

      button:focus-visible {
        outline: 2px solid var(--accent);
        outline-offset: 2px;
      }

      @media(max-width:370px) {
        .trains {
          padding: 2px 8px 0;
        }

        .train-row {
          padding: 11px 9px;
        }

        .actual {
          font-size: 1.1rem;
        }

        .journey {
          gap: 6px;
        }
      }

      @media(prefers-reduced-motion:reduce) {
        .moving-train,
        .track-fill {
          transition: none;
        }
      }
    `;
  }
}

if (!customElements.get('sncf-train-card')) {
  customElements.define('sncf-train-card', SncfTrainCard);
}
