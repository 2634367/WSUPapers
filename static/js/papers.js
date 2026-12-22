// The Papers screen: what you opened, last opened first, and the PRMA card on
// Account that Send to PRMA needs.
const Papers = {
  // PRMA's address, or "" when the owner switched sending off.
  prma: "",

  async init( me ) {
    Dom.show( Dom.get( "papers-panel" ) , true );
    Dom.get( "papers-open-form" ).addEventListener( "submit" , ( event ) => {
      event.preventDefault();
      const value = Dom.get( "papers-open-input" ).value.trim();
      if ( value ) window.location.assign( this.goPath( value ) );
    } );
    Pager.sortable( "papers-table" , () => this.refresh() );
    Pager.search( "papers-table" , "papers-search" , () => this.refresh() );
    // A paper opened on the phone, or a title that was found.
    Changes.watch( "papers" , { screen: "papers" , refresh: () => this.refresh() } );
    await this.initPrma( me );
    await this.refresh();
  },

  goPath( value ) {
    return "/go?url=" + encodeURIComponent( value );
  },

  async refresh() {
    const params = Pager.params( "papers-table" );
    const page = await Pager.load( "papers-table" , "papers" , ( offset ) => Api.papers( offset , params ) , this.renderRow.bind( this ) );
    if ( page ) Dom.show( Dom.get( "papers-empty" ) , page.total === 0 && !Pager.narrowed( "papers-table" ) );
  },

  // Everything here is someone's own text or a publisher's: Dom.el builds it
  // with textContent, and the server only answers http(s) addresses.
  renderRow( paper ) {
    const button = ( key , handler ) => Dom.el( "button" , {
      class: "btn btn-sm btn-outline-secondary",
      attrs: { type: "button" },
      text: I18n.get( key ),
      on: { click: handler },
    } );
    // In the Home Screen app a new tab would be a window inside the app: /go
    // hands the paper to Safari itself, and the site's own address goes there.
    const link = ( key , href ) => Dom.el( "a" , {
      class: "btn btn-sm btn-outline-secondary",
      attrs: Dom.homeScreen()
        ? { href: href.startsWith( "/" ) ? href : Dom.safari( href ) }
        : { href: href , target: "_blank" , rel: "noopener noreferrer" },
      text: I18n.get( key ),
    } );
    const send = button( "papers.prma_button" , () => this.send( paper ) );
    send.setAttribute( "data-write" , "" );
    const remove = button( "papers.delete_button" , () => this.remove( paper ) );
    remove.className = "btn btn-sm btn-outline-danger";
    remove.setAttribute( "data-write" , "" );

    const about = [ Dom.el( "div" , { class: "fw-semibold" , text: paper.title } ) ];
    const under = paper.doi || paper.url;
    if ( !under.endsWith( paper.title ) ) about.push( Dom.el( "div" , { class: "small text-body-secondary" , text: under } ) );
    if ( paper.prma_sent_at && this.prma ) about.push( Dom.badge( I18n.get( "papers.prma_sent" ) , "success" ) );
    if ( paper.list_sent_at && this.prma ) about.push( Dom.badge( I18n.get( "papers.list_sent" ) , "success" ) );

    Dom.get( "papers-table" ).querySelector( "tbody" ).appendChild( Dom.el( "tr" , { children: [
      Dom.el( "td" , { class: "text-break" , children: about } ),
      Dom.el( "td" , { class: "text-nowrap" , children: [ Dom.when( paper.opened_at ) ] } ),
      Dom.el( "td" , { class: "text-nowrap" , children: [ Dom.rowActions( paper.title , [
        link( "papers.open_button" , this.goPath( paper.url ) ),
        this.prma ? send : null,
        button( "papers.copy_button" , () => Dom.copy( Dom.el( "span" , { text: paper.open_url } ) ) ),
        link( "papers.original_button" , paper.url ),
        remove,
      ] ) ] } ),
    ] } ) );
  },

  async send( paper ) {
    try {
      const sent = await Api.sendPaperToPrma( paper.id );
      await this.refresh();
      Dom.toast( [ I18n.get( "papers.prma_done" ) , sent.message ].filter( Boolean ).join( " " ) , "ok" );
    } catch ( error ) {
      App.showError( error.message );
    }
  },

  async remove( paper ) {
    const remove = async () => { await Api.deletePaper( paper.id ); await this.refresh(); };
    const restore = async () => { await Api.restorePaper( paper.id ); await this.refresh(); };
    try {
      await remove();
    } catch ( error ) {
      App.showError( error.message );
      return;
    }
    Undo.record( { label: I18n.get( "undo.deleted_paper" ) , toast: true , undo: restore , redo: remove } );
  },

  // --- the PRMA card on Account ---------------------------------------------

  async initPrma( me ) {
    let account;
    try {
      account = await Api.prmaAccount();
    } catch ( error ) {
      return; // The list works without it.
    }
    this.prma = account.url;
    if ( !account.url || me.auth !== "session" || me.viewing ) return;
    Dom.show( Dom.get( "prma-panel" ) , true );
    const address = Dom.get( "prma-address" );
    address.href = account.url;
    Dom.text( address , account.url.replace( /^https?:\/\// , "" ) );
    Dom.onSubmit( Dom.get( "prma-form" ) , ( event ) => {
      event.preventDefault();
      return this.saveKey( Dom.get( "prma-key" ).value , "ui.saved" );
    } );
    Dom.onPress( Dom.get( "prma-clear-button" ) , async () => {
      if ( await Dom.confirm( I18n.get( "prma.clear_confirm" ) ) ) await this.saveKey( "" , "prma.cleared" );
    } );
    Dom.get( "prma-list" ).addEventListener( "change" , () => this.saveList() );
    this.renderPrma( account );
    // PRMA is asked for its lists only once the card is looked at.
    new IntersectionObserver( ( entries ) => {
      if ( entries.some( ( entry ) => entry.isIntersecting ) ) this.loadLists();
    } ).observe( Dom.get( "prma-panel" ) );
  },

  // The account as last answered, and whether its lists were asked for.
  account: null,
  listsAsked: false,

  renderPrma( account ) {
    this.account = account;
    const hasKey = account.has_key;
    Dom.show( Dom.get( "prma-list-box" ) , hasKey );
    this.renderLists( account.list ? [ { slug: account.list , name: account.list_name } ] : [] );
    this.listNote( account.list_note );
    const status = Dom.get( "prma-status" );
    Dom.text( status , I18n.get( hasKey ? "prma.status_set" : "prma.status_none" ) );
    status.className = "badge " + ( hasKey ? "text-bg-success" : "text-bg-secondary" );
    Dom.show( Dom.get( "prma-clear-button" ) , hasKey );
  },

  listNote( words ) {
    Dom.text( Dom.get( "prma-list-note" ) , words );
    Dom.show( Dom.get( "prma-list-note" ) , words !== "" );
  },

  renderLists( lists ) {
    const option = ( slug , name ) => Dom.el( "option" , { attrs: { value: slug } , text: name } );
    const select = Dom.get( "prma-list" );
    select.replaceChildren( option( "" , I18n.get( "prma.list_off" ) ) , ...lists.map( ( list ) => option( list.slug , list.name ) ) );
    select.value = this.account.list;
  },

  async loadLists() {
    if ( this.listsAsked || !this.account.has_key ) return;
    this.listsAsked = true;
    try {
      const lists = ( await Api.prmaLists() ).lists;
      const chosen = this.account.list;
      // One since locked, renamed or deleted in PRMA is still what is saved.
      if ( chosen && !lists.some( ( list ) => list.slug === chosen ) ) lists.push( { slug: chosen , name: this.account.list_name } );
      this.renderLists( lists );
      if ( !lists.length ) this.listNote( I18n.get( "prma.list_none" ) );
    } catch ( error ) {
      this.listsAsked = false;
      this.listNote( error.message );
    }
  },

  async saveList() {
    const select = Dom.get( "prma-list" );
    select.disabled = true;
    try {
      this.account = await Api.setPrmaList( select.value );
      this.listNote( this.account.list_note );
      Dom.toast( I18n.get( "prma.list_saved" ) , "ok" );
    } catch ( error ) {
      App.showError( error.message );
    }
    select.value = this.account.list;
    select.disabled = false;
  },

  async saveKey( key , done ) {
    try {
      const account = await Api.setPrmaKey( key );
      Dom.get( "prma-key" ).value = "";
      this.renderPrma( account );
      this.listsAsked = false;
      this.loadLists();
      Dom.toast( I18n.get( done ) , "ok" );
    } catch ( error ) {
      App.showError( error.message );
    }
  },
};
